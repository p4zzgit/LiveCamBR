import sys, os, time, threading, queue, traceback
from string import Template
from pathlib import Path
# Sem isto a webcam via Media Foundation demora muito para abrir.
os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")
import cv2
cv2.setNumThreads(2)
import numpy as np
import pyvirtualcam
from PySide6.QtCore import Qt, QThread, Signal, QSettings, QTimer, QRectF
from PySide6.QtGui import QImage, QPixmap, QColor, QPainter, QBrush
from PySide6.QtMultimedia import QMediaDevices
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton, QComboBox,
    QFileDialog, QVBoxLayout, QHBoxLayout, QMessageBox, QFrame, QSizePolicy, QDialog,
    QLineEdit, QPlainTextEdit, QCheckBox
)
from engine import FaceSwapEngine
from mobile import MobileServer
import apkbuild

ROOT = Path(__file__).resolve().parent.parent
MODEL = ROOT / "models" / "inswapper_128.onnx"

# Media Foundation entrega 30 FPS em HD; o DirectShow limita muitas webcams a 10.
# A lista e a captura usam o mesmo backend, pois a numeracao muda entre eles.
def camera_list(max_devices=8):
    for backend in (cv2.CAP_MSMF, cv2.CAP_DSHOW):
        found = []
        for i in range(max_devices):
            cap = cv2.VideoCapture(i, backend)
            if cap.isOpened():
                ok, _ = cap.read()
                if ok:
                    found.append((i, backend))
            cap.release()
        if found:
            return found
    return []

def read_image(path):
    """Como o cv2.imread, mas aceita caminhos com acento no Windows."""
    try:
        return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    except (OSError, ValueError, cv2.error):
        return None

def settings():
    """Preferencias do usuario, guardadas entre uma abertura e outra."""
    return QSettings("P4ZZ", "LiveCamBR")

def friendly_error(e):
    """Explica o erro e diz o que fazer; o detalhe tecnico vai em outro campo."""
    text = str(e)
    if "OBS" in text:
        return text.split("\n\nDetalhe:")[0]
    if "Nenhum rosto" in text:
        return text + "\n\nUse uma foto nitida, bem iluminada e com o rosto de frente."
    if isinstance(e, FileNotFoundError):
        return text + "\n\nCopie o arquivo para a pasta models e tente de novo."
    if type(e).__module__.startswith(("requests", "urllib")):
        return ("Nao foi possivel baixar os modelos de deteccao.\n\n"
                "Na primeira execucao e preciso ter internet. Confira a conexao e tente de novo.")
    if "webcam" in text.lower():
        return (text + "\n\n1. Feche outros programas que usam a camera (chamadas, navegador).\n"
                "2. No Windows, abra Configuracoes > Privacidade e seguranca > Camera e permita o acesso.\n"
                "3. Clique em 'Atualizar webcams' e tente de novo.")
    if any(word in text for word in ("GPU", "Dml", "DML", "CUDA")):
        return ("A placa de video nao pode ser usada.\n\n"
                "1. Atualize o driver da placa de video.\n"
                "2. Execute reinstalar_gpu.bat.\n"
                "3. Ou mude 'Execução' para 'CPU' (mais lento).")
    return ("Ocorreu um erro inesperado.\n\nFeche e abra o programa. "
            "Se repetir, clique em 'Show Details' e guarde o texto.")

def draw_label(frame):
    """Marca discreta, mas legivel, no canto inferior esquerdo."""
    text, font = "P4zzDEV", cv2.FONT_HERSHEY_SIMPLEX
    scale = max(frame.shape[0] / 1800, 0.34)
    (w, h), base = cv2.getTextSize(text, font, scale, 1)
    x, y, pad = 8, frame.shape[0] - 8, 4
    roi = frame[y - h - base - 2 * pad:y, x:x + w + 2 * pad]
    roi[:] = cv2.convertScaleAbs(roi, alpha=0.6)  # fundo semitransparente
    cv2.putText(frame, text, (x + pad, y - base - pad + 1), font, scale,
                (220, 220, 220), 1, cv2.LINE_AA)


class LatestFrame:
    """Le a webcam em thread propria e guarda somente o quadro mais recente."""
    def __init__(self, cap):
        self.cap = cap
        self.frame = None
        self.new = threading.Event()
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while self.running:
            ok, frame = self.cap.read()
            if not ok:
                time.sleep(0.01)
                continue
            self.frame = frame
            self.new.set()

    def read(self):
        if not self.new.wait(0.5):
            return False, None
        self.new.clear()
        return True, self.frame

    def stop(self):
        self.running = False
        self.thread.join(2)


class ApkWorker(QThread):
    line = Signal(str)
    done = Signal(bool, str)

    def __init__(self, name, logo, dest):
        super().__init__()
        self.name, self.logo, self.dest = name, logo, dest

    def run(self):
        try:
            apkbuild.build_apk(self.name, self.logo, self.dest, self.line.emit)
            self.done.emit(True, self.dest)
        except Exception as e:
            self.done.emit(False, str(e))


class NoWheelCombo(QComboBox):
    """Caixa de selecao que so muda por clique/teclado; a roda do mouse rola a tela."""
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()


class ClickableLabel(QLabel):
    clicked = Signal()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()


class PreviewFrame(QWidget):
    """Moldura de monitor (desktop) ou de celular (mobile) ao redor da previa."""
    def __init__(self, screen):
        super().__init__()
        self.screen_label = screen
        screen.setParent(self)
        self.mode = "desktop"
        self.setMinimumSize(420, 300)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)

    def set_mode(self, mode):
        self.mode = mode
        self.relayout()
        self.update()

    def geometry_for(self):
        w, h = self.width() - 4, self.height() - 4
        if self.mode == "mobile":
            side, top = 10, 28
            sh = min(h - 2 * top, (w - 2 * side) * 19 / 9)
            sw = sh * 9 / 19
            return sw, sh, side, top
        pad = 10
        sw = min(w - 2 * pad, (h - 2 * pad - 14) * 16 / 9)
        return sw, sw * 9 / 16, pad, pad

    def relayout(self):
        sw, sh, px, py = self.geometry_for()
        if sw < 10 or sh < 10:
            return
        total_w, total_h = sw + 2 * px, sh + 2 * py + (14 if self.mode == "desktop" else 0)
        x0, y0 = (self.width() - total_w) / 2, (self.height() - total_h) / 2
        self.screen_label.setGeometry(int(x0 + px), int(y0 + py), int(sw), int(sh))
        self._body = QRectF(x0, y0, total_w, total_h)

    def resizeEvent(self, event):
        self.relayout()

    def paintEvent(self, event):
        if not hasattr(self, "_body"):
            self.relayout()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor("#3a3a3f"))
        painter.setBrush(QBrush(QColor("#111114")))
        body = self._body
        painter.drawRoundedRect(body, 26 if self.mode == "mobile" else 12, 26 if self.mode == "mobile" else 12)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor("#2a2a30")))
        if self.mode == "mobile":  # alto-falante / camera frontal
            painter.drawRoundedRect(QRectF(body.center().x() - 24, body.top() + 10, 48, 6), 3, 3)
        else:  # queixo do monitor
            painter.drawRoundedRect(QRectF(body.center().x() - 20, body.bottom() - 11, 40, 4), 2, 2)


class CameraWorker(QThread):
    frame_ready = Signal(QImage, float)
    status = Signal(str)
    failed = Signal(str, str)

    def __init__(self, camera, width, height, det_size, source_image, use_gpu, virtual_camera):
        super().__init__()
        self.camera_index, self.backend = camera
        self.width, self.height = width, height
        self.det_size = det_size
        self.source_image = source_image
        self.use_gpu = use_gpu
        self.virtual_camera = virtual_camera
        self.running = True
        self.mobile = None  # MobileServer opcional
        self.mirror_mobile = True  # espelha so o video enviado ao celular

    def stop(self):
        self.running = False

    def _infer_loop(self, engine, reader, ready):
        def deliver(item):
            while self.running:
                try:
                    ready.put(item, timeout=0.2)
                    return
                except queue.Full:
                    pass
        try:
            last_frame = time.monotonic()
            while self.running:
                ok, frame = reader.read()
                if not ok:
                    if time.monotonic() - last_frame > 8:
                        raise RuntimeError("A webcam abriu, mas nao esta enviando imagem.")
                    continue
                last_frame = time.monotonic()
                if frame.shape[:2] != (self.height, self.width):
                    frame = cv2.resize(frame, (self.width, self.height))
                deliver((frame, engine.infer(frame)))
        except Exception as e:
            deliver(e)

    def run(self):
        cap = None
        reader = None
        producer = None
        virtual = None
        try:
            self.status.emit("Carregando modelos...")
            engine = FaceSwapEngine(str(MODEL), self.use_gpu, self.det_size)
            engine.set_source(self.source_image)
            if not self.running:
                return
            self.status.emit("CPU ativa" if engine.provider == "CPUExecutionProvider" else f"GPU ativa: {engine.provider}")
            cap = cv2.VideoCapture(self.camera_index, self.backend)
            if self.backend == cv2.CAP_DSHOW:
                # No DirectShow o MJPG precisa vir depois do tamanho.
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            else:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            cap.set(cv2.CAP_PROP_FPS, 30)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            if not cap.isOpened():
                raise RuntimeError("Nao foi possivel abrir a webcam.")
            if self.virtual_camera:
                try:
                    virtual = pyvirtualcam.Camera(width=self.width, height=self.height,
                        fps=30, fmt=pyvirtualcam.PixelFormat.BGR, backend="obs")
                except RuntimeError as e:
                    raise RuntimeError(
                        "A OBS Virtual Camera nao esta disponivel. Instale o OBS Studio, "
                        "clique uma vez em 'Iniciar camera virtual', pare a camera no OBS "
                        f"e feche o OBS.\n\nDetalhe: {e}") from e
                self.status.emit("Ao vivo + OBS Virtual Camera")
            else:
                self.status.emit("Ao vivo")
            reader = LatestFrame(cap)
            last = time.perf_counter()
            fps = 0.0
            count = 0
            # A GPU trabalha no proximo quadro enquanto este e colado e enviado.
            ready = queue.Queue(maxsize=1)
            producer = threading.Thread(target=self._infer_loop,
                                        args=(engine, reader, ready), daemon=True)
            producer.start()
            while self.running:
                try:
                    item = ready.get(timeout=0.2)
                except queue.Empty:
                    continue
                if isinstance(item, Exception):
                    raise item
                frame, swapped = item
                result = engine.compose(frame, swapped)
                clean = result.copy() if (self.mobile and self.mobile.wants_frames and self.mirror_mobile) else None
                # Identificacao permanente: aparece na previa e na camera virtual.
                draw_label(result)
                count += 1
                now = time.perf_counter()
                if now - last >= 1.0:
                    fps = count / (now-last)
                    count = 0
                    last = now
                if virtual:
                    virtual.send(result)
                if self.mobile and self.mobile.wants_frames:
                    if clean is not None:
                        sent = cv2.flip(clean, 1)
                        draw_label(sent)  # marca desenhada depois, para o texto nao ficar invertido
                        self.mobile.push(sent)
                    else:
                        self.mobile.push(result)
                rgb = cv2.cvtColor(result, cv2.COLOR_BGR2RGB)
                h, w, ch = rgb.shape
                qimg = QImage(rgb.data, w, h, ch*w, QImage.Format_RGB888).copy()
                self.frame_ready.emit(qimg, fps)
        except Exception as e:
            self.failed.emit(friendly_error(e), traceback.format_exc())
        finally:
            self.running = False
            if producer:
                producer.join(3)
            if reader:
                reader.stop()
            if cap:
                cap.release()
            if virtual:
                virtual.close()
            self.status.emit("Parado")

THEMES = {
    "dark": dict(bg="#000000", card="#0c0c0c", line="#222222", field="#151515", edge="#2c2c2c",
                 hover="#222222", text="#f2f2f2", muted="#8a8a8a", preview="#050505",
                 off="#0f0f0f", offtext="#4d4d4d", danger="#fca5a5", dangerbg="#2a1215"),
    "light": dict(bg="#f4f4f5", card="#ffffff", line="#e4e4e7", field="#ffffff", edge="#d4d4d8",
                  hover="#ededf0", text="#18181b", muted="#6b7280", preview="#ffffff",
                  off="#ececee", offtext="#a1a1aa", danger="#b91c1c", dangerbg="#fee2e2"),
}

STYLE = """
QWidget { background:$bg; color:$text; font-family:'Segoe UI'; font-size:13px; }
QLabel { background:transparent; }
QFrame#card { background:$card; border:1px solid $line; border-radius:14px; }
QFrame#card QLabel, QFrame#card QPushButton { outline:0; }
QLabel#title { font-size:26px; font-weight:800; }
QLabel#subtitle { color:$muted; }
QLabel#section { color:$muted; font-size:11px; font-weight:700; }
QLabel#preview { background:$preview; border:none; border-radius:4px;
    color:$muted; font-size:15px; }
QLabel#thumb { background:$bg; border:1px dashed $edge; border-radius:10px; color:$muted; }
QLabel#thumb:hover { border-color:#a855f7; }
QLabel#note { color:$muted; font-size:12px; }
QComboBox { background:$field; border:1px solid $edge; border-radius:8px; padding:5px 10px; }
QComboBox:hover, QComboBox:focus { border-color:#a855f7; }
QComboBox::drop-down { border:none; background:transparent; width:26px; }
QComboBox::down-arrow { image:url("$arrow"); width:12px; height:8px; }
QComboBox QAbstractItemView { background:$field; color:$text; border:1px solid $edge;
    selection-background-color:#7c3aed; selection-color:#ffffff; outline:0; }
QPushButton { background:$field; border:1px solid $edge; border-radius:9px;
    padding:6px 14px; font-weight:600; }
QPushButton:hover { background:$hover; }
QPushButton#primary { border:none; color:#ffffff; font-size:14px; padding:12px;
    background:qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7c3aed, stop:1 #db2777); }
QPushButton#primary:hover {
    background:qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #8b5cf6, stop:1 #ec4899); }
QPushButton#danger { color:$danger; }
QPushButton#danger:hover { background:$dangerbg; }
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#danger:disabled {
    background:$off; border:1px solid $line; color:$offtext; }
QCheckBox { background:transparent; spacing:8px; }
QFrame#segment { background:$card; border:1px solid $line; border-radius:17px; }
QPushButton#seg { background:transparent; border:none; border-radius:13px;
    padding:5px 14px; color:$muted; }
QPushButton#seg:hover { color:$text; }
QPushButton#seg:checked { background:$hover; color:$text; }
"""

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("LiveCamBR by P4ZZ")
        self.resize(1240, 800)
        self.setMinimumSize(1120, 700)
        self.source_image = None
        self.worker = None
        self.restart_pending = False
        self.photo_path = ""
        self.mobile = MobileServer(settings().value("mobile_token", None, type=str) or None)
        settings().setValue("mobile_token", self.mobile.token)
        theme = settings().value("theme", "dark", type=str)
        self.build_ui()
        self.apply_theme(theme)
        self.refresh_cameras()
        self.load_settings()

    def load_settings(self):
        saved = settings()
        for key, box in (("resolution", self.resolution), ("execution", self.quality),
                         ("output", self.virtual)):
            index = saved.value(key, box.currentIndex(), type=int)
            if 0 <= index < box.count():
                box.setCurrentIndex(index)
        index = self.camera.findText(saved.value("camera", "", type=str))
        if index >= 0:
            self.camera.setCurrentIndex(index)
        path = saved.value("photo", "", type=str)
        image = read_image(path) if path and os.path.isfile(path) else None
        if image is not None:
            self.source_image, self.photo_path = image, path
            self.show_thumb(image)
            self.status_label.setText(f"Status: foto carregada — {Path(path).name}")

    def save_settings(self):
        saved = settings()
        saved.setValue("resolution", self.resolution.currentIndex())
        saved.setValue("execution", self.quality.currentIndex())
        saved.setValue("output", self.virtual.currentIndex())
        saved.setValue("photo", self.photo_path)
        if self.camera.currentData() is not None:
            saved.setValue("camera", self.camera.currentText())

    def build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(22, 18, 22, 14)
        layout.setSpacing(14)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.title = QLabel()
        self.title.setObjectName("title")
        subtitle = QLabel("Estúdio de substituição facial em tempo real")
        subtitle.setObjectName("subtitle")
        titles.addWidget(self.title)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch()
        self.fps_label = QLabel("FPS: --")
        self.fps_label.setObjectName("subtitle")
        header.addWidget(self.fps_label, 0, Qt.AlignVCenter)
        header.addSpacing(16)

        segment = QFrame()
        segment.setObjectName("segment")
        switch = QHBoxLayout(segment)
        switch.setContentsMargins(3, 3, 3, 3)
        switch.setSpacing(2)
        self.theme_btns = {}
        for name, caption in (("dark", "\u263e  Escuro"), ("light", "\u2600  Claro")):
            button = QPushButton(caption)
            button.setObjectName("seg")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _=False, theme=name: self.apply_theme(theme))
            switch.addWidget(button)
            self.theme_btns[name] = button
        header.addWidget(segment, 0, Qt.AlignVCenter)
        layout.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(16)
        self.preview = QLabel("Selecione uma foto e inicie a câmera")
        self.preview.setObjectName("preview")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setWordWrap(True)
        # Sem isto a imagem exibida aumentaria a janela a cada quadro.
        self.preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.preview_frame = PreviewFrame(self.preview)
        body.addWidget(self.preview_frame, 1)
        modes = QVBoxLayout()
        modes.setSpacing(6)
        modes.addStretch()
        self.mode_btns = {}
        for name, caption in (("desktop", "\U0001F5A5  Desktop"), ("mobile", "\U0001F4F1  Mobile")):
            button = QPushButton(caption)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _=False, m=name: self.set_preview_mode(m))
            modes.addWidget(button)
            self.mode_btns[name] = button
        modes.addStretch()
        body.addLayout(modes)
        self.set_preview_mode(settings().value("preview_mode", "desktop", type=str))

        # Duas colunas: todas as configuracoes visiveis ao mesmo tempo, sem rolagem.
        side = QVBoxLayout()   # coluna esquerda: rosto, webcam, execucao
        side.setSpacing(9)
        side2 = QVBoxLayout()  # coluna direita: celular, APK, iniciar/parar
        side2.setSpacing(9)

        def card(name, column=None):
            frame = QFrame()
            frame.setObjectName("card")
            box = QVBoxLayout(frame)
            box.setContentsMargins(12, 9, 12, 11)
            box.setSpacing(6)
            label = QLabel(name)
            label.setObjectName("section")
            box.addWidget(label)
            (column or side).addWidget(frame)
            return box

        self.thumb = ClickableLabel("Nenhuma foto")
        self.thumb.setObjectName("thumb")
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setFixedHeight(84)
        self.thumb.setCursor(Qt.PointingHandCursor)
        self.thumb_hint = QLabel("Clique em cima da foto para substituir")
        self.thumb_hint.setObjectName("note")
        self.thumb_hint.setAlignment(Qt.AlignCenter)
        self.thumb_hint.hide()
        self.photo_btn = QPushButton("Selecionar foto")
        self.remove_btn = QPushButton("Remover foto")
        self.remove_btn.setObjectName("danger")
        self.remove_btn.hide()
        box = card("ROSTO DE REFERÊNCIA")
        box.addWidget(self.thumb)
        box.addWidget(self.thumb_hint)
        box.addWidget(self.photo_btn)
        box.addWidget(self.remove_btn)

        self.camera = NoWheelCombo()
        self.refresh_btn = QPushButton("Atualizar webcams")
        self.resolution = NoWheelCombo()
        self.resolution.addItems(["Desempenho (640x480)", "Equilibrado (1280x720)", "Qualidade (1920x1080)"])
        self.resolution.setCurrentIndex(1)
        box = card("WEBCAM E QUALIDADE")
        box.addWidget(self.camera)
        box.addWidget(self.resolution)
        box.addWidget(self.refresh_btn)

        self.quality = NoWheelCombo()
        self.quality.addItems(["GPU (recomendado)", "CPU"])
        self.virtual = NoWheelCombo()
        self.virtual.addItems(["Somente pré-visualização", "OBS Virtual Camera"])
        box = card("EXECUÇÃO E SAÍDA")
        box.addWidget(self.quality)
        box.addWidget(self.virtual)
        self.mirror = QCheckBox("Espelhar vídeo no celular")
        self.mirror.setChecked(settings().value("mirror_mobile", True, type=bool))
        self.mirror.setCursor(Qt.PointingHandCursor)
        self.mirror.toggled.connect(self.on_mirror)
        box.addWidget(self.mirror)

        self.mobile_btn = QPushButton("Ativar servidor")
        self.qr_btn = QPushButton("Mostrar QR Code")
        self.qr_btn.setEnabled(False)
        self.mobile_note = QLabel("Desativado")
        self.mobile_note.setObjectName("note")
        self.mobile_note.setWordWrap(True)
        box = card("LIVECAMBR MOBILE (ANDROID)", side2)
        box.addWidget(self.mobile_btn)
        box.addWidget(self.qr_btn)
        box.addWidget(self.mobile_note)

        self.apk_name = QLineEdit(settings().value("apk_name", "LiveCamBR Mobile", type=str))
        self.apk_name.setPlaceholderText("Nome do app")
        self.apk_logo = settings().value("apk_logo", "", type=str)
        self.logo_btn = QPushButton("Escolher logo")
        self.apk_btn = QPushButton("Gerar APK")
        self.apk_note = QLabel("")
        self.apk_note.setObjectName("note")
        self.apk_note.setWordWrap(True)
        self.show_logo_note()
        box = card("GERAR APK", side2)
        box.addWidget(self.apk_name)
        box.addWidget(self.logo_btn)
        box.addWidget(self.apk_btn)
        box.addWidget(self.apk_note)

        side.addStretch()
        side2.addStretch()
        self.start_btn = QPushButton("Iniciar câmera")
        self.start_btn.setObjectName("primary")
        self.stop_btn = QPushButton("Parar")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setEnabled(False)
        side2.addWidget(self.start_btn)
        side2.addWidget(self.stop_btn)

        columns = QHBoxLayout()
        columns.setSpacing(12)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.addLayout(side, 1)
        columns.addLayout(side2, 1)
        panel = QWidget()
        panel.setLayout(columns)
        panel.setFixedWidth(600)
        body.addWidget(panel)
        layout.addLayout(body, 1)

        footer = QHBoxLayout()
        self.status_label = QLabel("Status: aguardando")
        self.status_label.setObjectName("subtitle")
        note = QLabel("© 2027 P4zzDEV - Todos os Direitos Reservados")
        note.setObjectName("note")
        footer.addWidget(self.status_label)
        footer.addStretch()
        footer.addWidget(note)
        layout.addLayout(footer)

        for button in (self.photo_btn, self.remove_btn, self.refresh_btn, self.start_btn, self.stop_btn,
                       self.mobile_btn, self.qr_btn, self.logo_btn, self.apk_btn):
            button.setCursor(Qt.PointingHandCursor)
        self.apply_theme("dark")
        self.photo_btn.clicked.connect(self.select_photo)
        self.thumb.clicked.connect(self.select_photo)
        self.remove_btn.clicked.connect(self.remove_photo)
        self.start_btn.clicked.connect(self.on_start_clicked)
        self.stop_btn.clicked.connect(self.stop_camera)
        self.refresh_btn.clicked.connect(self.refresh_cameras)
        self.mobile_btn.clicked.connect(self.toggle_mobile)
        self.qr_btn.clicked.connect(self.show_qr)
        self.logo_btn.clicked.connect(self.choose_logo)
        self.apk_btn.clicked.connect(self.generate_apk)
        self.mobile_timer = QTimer(self)
        self.mobile_timer.timeout.connect(self.update_mobile_status)

    def set_preview_mode(self, mode):
        mode = mode if mode in self.mode_btns else "desktop"
        self.mode_btns[mode].setChecked(True)
        self.preview_frame.set_mode(mode)
        settings().setValue("preview_mode", mode)

    def on_mirror(self, on):
        settings().setValue("mirror_mobile", on)
        if self.worker:
            self.worker.mirror_mobile = on  # vale na hora, sem reiniciar

    def show_logo_note(self):
        self.apk_note.setText(f"Logo: {Path(self.apk_logo).name}" if self.apk_logo and Path(self.apk_logo).is_file()
                              else "Logo: padrão do LiveCamBR")

    def choose_logo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Escolher logo", "", "Imagens (*.png *.jpg *.jpeg *.bmp *.webp)")
        if path:
            self.apk_logo = path
            settings().setValue("apk_logo", path)
        self.show_logo_note()

    def generate_apk(self):
        name = self.apk_name.text().strip() or "LiveCamBR Mobile"
        settings().setValue("apk_name", name)
        logo = self.apk_logo if self.apk_logo and Path(self.apk_logo).is_file() else ""
        dest, _ = QFileDialog.getSaveFileName(self, "Salvar APK", str(ROOT / "LiveCamBR-Mobile.apk"), "APK (*.apk)")
        if not dest:
            return
        self.apk_btn.setEnabled(False)
        dialog = QDialog(self)
        dialog.setWindowTitle("Gerando APK")
        dialog.resize(640, 360)
        box = QVBoxLayout(dialog)
        log = QPlainTextEdit()
        log.setReadOnly(True)
        box.addWidget(log)
        close = QPushButton("Aguarde...")
        close.setEnabled(False)
        close.clicked.connect(dialog.accept)
        box.addWidget(close)
        dialog.reject = lambda: None  # nao fecha no meio do build
        self.apk_worker = ApkWorker(name, logo, dest)
        self.apk_worker.line.connect(log.appendPlainText)

        def finished(ok, info):
            self.apk_btn.setEnabled(True)
            close.setEnabled(True)
            close.setText("Fechar")
            del dialog.reject
            log.appendPlainText(f"\nAPK salvo em:\n{info}" if ok else f"\nERRO:\n{info}")
            self.apk_note.setText("APK gerado." if ok else "Falha ao gerar o APK.")
        self.apk_worker.done.connect(finished)
        self.apk_worker.start()
        dialog.exec()

    def apply_theme(self, name):
        self.theme = name if name in THEMES else "dark"
        colors = THEMES[self.theme]
        arrow = (ROOT / "app" / "seta.svg").as_posix()
        self.setStyleSheet(Template(STYLE).substitute(colors, arrow=arrow))
        self.title.setText("LiveCamBR <span style='font-size:13px;color:%s;'>by P4ZZ</span>"
                           % colors["muted"])
        self.theme_btns[self.theme].setChecked(True)
        settings().setValue("theme", self.theme)

    def show_thumb(self, image):
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        qimg = QImage(rgb.data, w, h, ch*w, QImage.Format_RGB888).copy()
        self.thumb.setPixmap(QPixmap.fromImage(qimg).scaled(
            250, 78, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.update_photo_controls()

    def update_photo_controls(self):
        loaded = self.source_image is not None
        self.photo_btn.setVisible(not loaded)
        self.thumb_hint.setVisible(loaded)
        self.remove_btn.setVisible(loaded)
        # Com a camera ligada o rosto ja esta em uso: pare antes de remover.
        self.remove_btn.setEnabled(self.worker is None)

    def remove_photo(self):
        self.source_image = None
        self.photo_path = ""
        self.thumb.setText("Nenhuma foto")  # o texto substitui a miniatura
        self.update_photo_controls()
        self.save_settings()
        self.status_label.setText("Status: foto removida")

    def refresh_cameras(self):
        previous = self.camera.currentText()
        self.camera.clear()
        devices = camera_list()
        # O Qt lista as cameras na mesma ordem do Media Foundation.
        names = [d.description() for d in QMediaDevices.videoInputs()]
        for i, backend in devices:
            known = backend == cv2.CAP_MSMF and i < len(names)
            self.camera.addItem(names[i] if known else f"Webcam {i}", (i, backend))
        if not devices:
            self.camera.addItem("Nenhuma webcam detectada", None)
        index = self.camera.findText(previous)
        if index >= 0:
            self.camera.setCurrentIndex(index)

    def select_photo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Selecionar foto", "",
                    "Imagens (*.png *.jpg *.jpeg *.bmp)")
        if not path:
            return
        image = read_image(path)
        if image is None:
            QMessageBox.warning(self, "Imagem invalida", "Nao foi possivel abrir a imagem.")
            return
        self.source_image = image
        self.photo_path = path
        self.show_thumb(image)
        self.save_settings()
        note = " (clique em Reiniciar câmera para aplicar)" if self.worker else ""
        self.status_label.setText(f"Status: foto carregada — {Path(path).name}{note}")

    def on_start_clicked(self):
        if self.worker:  # ja esta rodando: reinicia com as configuracoes atuais
            self.restart_pending = True
            self.stop_camera()
        else:
            self.start_camera()

    def start_camera(self):
        if self.source_image is None:
            QMessageBox.information(self, "Foto necessaria", "Selecione primeiro uma foto com rosto autorizado.")
            return
        if not MODEL.exists():
            QMessageBox.critical(self, "Modelo ausente",
                "Coloque o arquivo inswapper_128.onnx na pasta models.")
            return
        camera = self.camera.currentData()
        if camera is None:
            QMessageBox.warning(self, "Webcam", "Nenhuma webcam disponivel.")
            return
        profiles = {"Desempenho (640x480)": (640, 480, (320, 320)),
                    "Equilibrado (1280x720)": (1280, 720, (320, 320)),
                    "Qualidade (1920x1080)": (1920, 1080, (640, 640))}
        w, h, det_size = profiles[self.resolution.currentText()]
        use_gpu = self.quality.currentIndex() == 0
        virtual = self.virtual.currentIndex() == 1
        self.worker = CameraWorker(tuple(camera),w,h,det_size,self.source_image.copy(),use_gpu,virtual)
        self.worker.frame_ready.connect(self.show_frame)
        self.worker.mobile = self.mobile
        self.worker.mirror_mobile = self.mirror.isChecked()
        self.worker.status.connect(lambda s: self.status_label.setText("Status: "+s))
        self.worker.failed.connect(self.show_error)
        self.worker.finished.connect(self.on_finished)
        self.save_settings()
        self.worker.start()
        self.start_btn.setText("Reiniciar câmera")
        self.stop_btn.setEnabled(True)
        self.update_photo_controls()

    def toggle_mobile(self):
        if self.mobile.running:
            self.mobile.stop()
            self.mobile_timer.stop()
        else:
            try:
                self.mobile.start()
            except Exception as e:
                QMessageBox.warning(self, "LiveCamBR Mobile",
                    f"Nao foi possivel ativar o servidor (porta {self.mobile.port} ocupada?).\n\n{e}")
                return
        self.mobile_timer.start(1000) if self.mobile.running else None
        self.update_mobile_status()

    def update_mobile_status(self):
        on = self.mobile.running
        self.mobile_btn.setText("Desativar servidor" if on else "Ativar servidor")
        self.qr_btn.setEnabled(on)
        if not on:
            self.mobile_note.setText("Desativado")
            return
        n = self.mobile.viewers
        self.mobile_note.setText(f"Ativo em {self.mobile.web_url().split('/?')[0].replace('http://', '')}"
                                 f" — {n} celular(es) conectado(s)")

    def show_qr(self):
        import segno
        matrix = [list(r) for r in segno.make(self.mobile.connect_url(), error="m").matrix]
        scale, quiet = 8, 3
        size = (len(matrix) + 2 * quiet) * scale
        img = QImage(size, size, QImage.Format_RGB32)
        img.fill(QColor("white"))
        painter = QPainter(img)
        for y, row in enumerate(matrix):
            for x, bit in enumerate(row):
                if bit:
                    painter.fillRect((x + quiet) * scale, (y + quiet) * scale, scale, scale, QColor("black"))
        painter.end()
        dialog = QDialog(self)
        dialog.setWindowTitle("LiveCamBR Mobile - QR Code")
        box = QVBoxLayout(dialog)
        qr = QLabel()
        qr.setPixmap(QPixmap.fromImage(img))
        box.addWidget(qr, 0, Qt.AlignCenter)
        info = QLabel("No app LiveCamBR Mobile, toque em 'Ler QR Code'.\n"
                      f"Sem o app, abra no Chrome do celular:\n{self.mobile.web_url()}")
        info.setAlignment(Qt.AlignCenter)
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(info)
        renew = QPushButton("Gerar novo codigo (celulares precisam parear de novo)")
        def renewed():
            self.mobile.new_token()
            settings().setValue("mobile_token", self.mobile.token)
            dialog.accept()
            self.show_qr()
        renew.clicked.connect(renewed)
        box.addWidget(renew)
        dialog.exec()

    def show_frame(self, image, fps):
        # Quadros que ja estavam na fila quando se clicou em Parar sao descartados.
        if not self.worker or not self.worker.running:
            return
        self.preview.setPixmap(QPixmap.fromImage(image).scaled(
            self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.fps_label.setText(f"FPS: {fps:.1f}")

    def show_error(self, message, detail):
        box = QMessageBox(QMessageBox.Critical, "Falha no processamento", message, parent=self)
        box.setDetailedText(detail)
        box.exec()

    def stop_camera(self):
        if not self.worker:
            return
        self.worker.stop()
        self.stop_btn.setEnabled(False)
        self.start_btn.setEnabled(False)
        self.status_label.setText("Status: reiniciando..." if self.restart_pending else "Status: parando...")
        self.preview.setText("Parando...")
        self.fps_label.setText("FPS: --")

    def on_finished(self):
        self.worker = None
        self.preview.setText("Câmera parada")
        self.fps_label.setText("FPS: --")
        self.status_label.setText("Status: parado")
        self.start_btn.setText("Iniciar câmera")
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.update_photo_controls()
        if self.restart_pending:
            self.restart_pending = False
            self.start_camera()

    def closeEvent(self, event):
        self.save_settings()
        self.mobile.stop()
        if self.worker:
            self.worker.stop()
            self.worker.wait(20000)
        event.accept()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
