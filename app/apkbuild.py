"""Gera o APK do LiveCamBR Mobile com nome e logo personalizados.

Copia o projeto Android para uma pasta de trabalho (o original nunca e alterado),
troca o nome e o icone e chama o Gradle. O APK sai assinado em modo debug, que o
Android instala normalmente.
"""
import glob, os, re, shutil, subprocess, sys
from pathlib import Path
from xml.sax.saxutils import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / "android"
WORK = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "LiveCamBR" / "apkbuild"
DEFAULT_NAME = "LiveCamBR Mobile"
ICON_SIZES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


class BuildError(Exception):
    pass


def find_gradle():
    """Procura o Gradle: pasta do Android Studio, GRADLE_HOME ou PATH."""
    candidates = []
    if os.environ.get("GRADLE_HOME"):
        candidates.append(os.path.join(os.environ["GRADLE_HOME"], "bin", "gradle.bat"))
    local = os.environ.get("LOCALAPPDATA", "")
    candidates += sorted(glob.glob(os.path.join(local, "Android", "gradle-*", "bin", "gradle.bat")), reverse=True)
    candidates += sorted(glob.glob(str(Path.home() / ".gradle" / "wrapper" / "dists" / "*" / "*" / "gradle-*" / "bin" / "gradle.bat")), reverse=True)
    found = shutil.which("gradle")
    if found:
        candidates.append(found)
    for c in candidates:
        if os.path.isfile(c):
            return c
    raise BuildError("Gradle nao encontrado. Instale o Android Studio (ele traz o Gradle).")


def sdk_dir():
    props = PROJECT / "local.properties"
    if props.is_file():
        m = re.search(r"^sdk\.dir=(.+)$", props.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1).strip().replace("\\:", ":").replace("\\\\", "\\")
    for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(key):
            return os.environ[key]
    guess = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk")
    if os.path.isdir(guess):
        return guess
    raise BuildError("Android SDK nao encontrado. Instale o Android Studio.")


def write_icons(logo, res):
    """Gera mipmap-*/ic_launcher.png a partir da imagem escolhida (recorte quadrado central)."""
    image = QImage(str(logo))
    if image.isNull():
        raise BuildError("Nao consegui abrir a imagem do logo.")
    side = min(image.width(), image.height())
    image = image.copy((image.width() - side) // 2, (image.height() - side) // 2, side, side)
    for density, size in ICON_SIZES.items():
        out = QImage(size, size, QImage.Format_ARGB32)
        out.fill(Qt.transparent)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(out.rect(), image)
        painter.end()
        folder = res / f"mipmap-{density}"
        folder.mkdir(parents=True, exist_ok=True)
        if not out.save(str(folder / "ic_launcher.png"), "PNG"):
            raise BuildError("Falha ao gravar o icone.")


def prepare(name, logo):
    """Copia o projeto e aplica nome e logo. Retorna a pasta do projeto de trabalho."""
    WORK.mkdir(parents=True, exist_ok=True)
    work = WORK / "android"
    src = work / "app" / "src"
    if src.exists():
        shutil.rmtree(src)
    work.mkdir(exist_ok=True)
    (work / "app").mkdir(exist_ok=True)
    shutil.copytree(PROJECT / "app" / "src", src)
    for f in ("build.gradle.kts", "settings.gradle.kts", "gradle.properties"):
        shutil.copy2(PROJECT / f, work / f)
    shutil.copy2(PROJECT / "app" / "build.gradle.kts", work / "app" / "build.gradle.kts")
    (work / "local.properties").write_text("sdk.dir=" + sdk_dir().replace("\\", "/") + "\n", encoding="utf-8")

    main = src / "main"
    safe = escape(name, {'"': "&quot;"})
    manifest = main / "AndroidManifest.xml"
    text = manifest.read_text(encoding="utf-8")
    text = re.sub(r'android:label="[^"]*"', f'android:label="{safe}"', text, count=1)
    if logo:
        write_icons(logo, main / "res")
        (main / "res" / "drawable" / "ic_launcher.xml").unlink(missing_ok=True)
        text = text.replace("@drawable/ic_launcher", "@mipmap/ic_launcher")
    manifest.write_text(text, encoding="utf-8")
    # titulo exibido no topo da tela do app
    for layout in (main / "res").glob("layout*/activity_main.xml") if name != DEFAULT_NAME else []:
        t = layout.read_text(encoding="utf-8")
        layout.write_text(t.replace('android:text="LiveCamBR"', f'android:text="{safe}"'), encoding="utf-8")
    return work


def build_apk(name, logo, dest, log=print):
    """Compila e copia o APK para `dest`. `log(texto)` recebe o andamento."""
    name = (name or "").strip() or "LiveCamBR Mobile"
    log("Preparando o projeto...")
    work = prepare(name, logo or None)
    gradle = find_gradle()
    log(f"Gradle: {gradle}")
    log("Compilando (a primeira vez pode demorar alguns minutos)...")
    env = dict(os.environ, ANDROID_HOME=sdk_dir())
    proc = subprocess.Popen(
        [gradle, "assembleDebug", "--console=plain", "--no-daemon"], cwd=work, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    tail = []
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            tail = (tail + [line])[-25:]
            log(line)
    if proc.wait() != 0:
        raise BuildError("O Gradle falhou:\n" + "\n".join(tail[-12:]))
    apk = work / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
    if not apk.is_file():
        raise BuildError("O build terminou, mas o APK nao foi encontrado.")
    shutil.copy2(apk, dest)
    log(f"Pronto: {dest}")
    return dest
