import os
os.environ.setdefault('OMP_NUM_THREADS', '4')
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')

import cv2
import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper
from insightface.app import FaceAnalysis
from insightface.app.common import Face
from insightface.model_zoo import get_model

CPU = 'CPUExecutionProvider'


def _conv_fp16(path):
    """Passa somente as convolucoes para meia precisao (cerca de 2x mais rapido).

    Converter o modelo inteiro para FP16 distorce o rosto na GPU; as demais
    operacoes continuam em FP32 e a imagem fica igual a do modelo original.
    """
    model = onnx.load(path)
    graph = model.graph
    weights = {i.name: i for i in graph.initializer}
    nodes = []
    for node in graph.node:
        if node.op_type != 'Conv':
            nodes.append(node)
            continue
        half_in = f'{node.name}_in16'
        nodes.append(helper.make_node('Cast', [node.input[0]], [half_in],
                                      name=half_in, to=TensorProto.FLOAT16))
        node.input[0] = half_in
        for name in node.input[1:]:
            tensor = weights[name]
            if tensor.data_type == TensorProto.FLOAT:
                tensor.CopyFrom(numpy_helper.from_array(
                    numpy_helper.to_array(tensor).astype(np.float16), name))
        out = node.output[0]
        node.output[0] = f'{out}_16'
        nodes.append(node)
        nodes.append(helper.make_node('Cast', [node.output[0]], [out],
                                      name=f'{node.name}_out32', to=TensorProto.FLOAT))
    del graph.node[:]
    graph.node.extend(nodes)
    for value in list(graph.input):
        if value.name in weights and weights[value.name].data_type == TensorProto.FLOAT16:
            graph.input.remove(value)
    return model.SerializeToString()


def _dynamic_shapes(path):
    """Remove os tamanhos fixos (640x640) do detector para o DirectML aceitar 320x320."""
    model = onnx.load(path)
    del model.graph.value_info[:]
    for i, output in enumerate(model.graph.output):
        for j, dim in enumerate(output.type.tensor_type.shape.dim):
            dim.Clear()
            dim.dim_param = f'o{i}_{j}'
    return model.SerializeToString()


def _soft_mask(size=256):
    """Mascara de borda suave, calculada uma unica vez."""
    mask = np.zeros((size, size), np.float32)
    edge = size // 16
    mask[2 * edge:-edge, edge:-edge] = 1.0  # topo mais recuado: nao invade o cabelo
    return cv2.GaussianBlur(mask, (0, 0), size / 40)


class FaceSwapEngine:
    def __init__(self, model_path, use_gpu=True, det_size=(320, 320)):
        if not os.path.isfile(model_path):
            raise FileNotFoundError(f'Modelo nao encontrado: {model_path}')

        import onnxruntime as ort
        available = ort.get_available_providers()
        self.provider = CPU
        if use_gpu:
            for name in ('DmlExecutionProvider', 'CUDAExecutionProvider'):
                if name in available:
                    self.provider = name
                    break
            else:
                raise RuntimeError(
                    'Nenhuma GPU habilitada no ONNX Runtime. '
                    f'Providers encontrados: {available}. Execute reinstalar_gpu.bat.'
                )
        if self.provider == 'CUDAExecutionProvider' and hasattr(ort, 'preload_dlls'):
            ort.preload_dlls()
        providers = [self.provider] if self.provider == CPU else [self.provider, CPU]

        options = ort.SessionOptions()
        options.log_severity_level = 3
        if self.provider == 'DmlExecutionProvider':
            options.enable_mem_pattern = False

        def session(model):
            made = ort.InferenceSession(model, options, providers=providers)
            # O ONNX Runtime cai para CPU sem gerar excecao: conferir a sessao real.
            if made.get_providers()[0] != self.provider:
                raise RuntimeError('A GPU nao foi carregada. Execute reinstalar_gpu.bat.')
            return made

        # Deteccao + reconhecimento: o inswapper precisa do embedding do rosto da
        # foto. Nos quadros da webcam roda somente o detector.
        self.analysis = FaceAnalysis(
            name='buffalo_l',
            allowed_modules=['detection', 'recognition'],
            providers=providers
        )
        self.analysis.prepare(
            ctx_id=0 if use_gpu else -1,
            det_size=det_size
        )
        if use_gpu:
            detector = self.analysis.det_model
            detector.session = session(_dynamic_shapes(detector.model_file))
        # O get_model le o emap do arquivo original; a sessao e trocada em seguida.
        self.swapper = get_model(model_path, providers=[CPU])
        if use_gpu:
            self.swapper.session = session(_conv_fp16(model_path))
        self.source_face = None
        self._kps = None
        self._mask = _soft_mask()

    @staticmethod
    def _largest(faces):
        faces.sort(
            key=lambda f: float((f.bbox[2]-f.bbox[0]) * (f.bbox[3]-f.bbox[1])),
            reverse=True
        )
        return faces[0]

    def set_source(self, image):
        faces = self.analysis.get(image)
        if not faces:
            raise ValueError('Nenhum rosto foi detectado na foto selecionada.')
        self.source_face = self._largest(faces)

    def _smooth(self, kps, width):
        """Reduz o tremor quando o rosto esta parado, sem atrasar movimentos."""
        if self._kps is not None:
            move = float(np.linalg.norm(kps - self._kps, axis=1).mean()) / max(width, 1.0)
            kps = self._kps + min(max(move * 25, 0.35), 1.0) * (kps - self._kps)
        self._kps = kps
        return kps

    def infer(self, frame):
        """Parte pesada (GPU): detecta e gera o rosto. Nao altera o quadro."""
        if self.source_face is None:
            return None
        bboxes, kpss = self.analysis.det_model.detect(frame, max_num=0, metric='default')
        if len(bboxes) == 0:
            self._kps = None
            return None
        face = self._largest([Face(bbox=b[:4], kps=k) for b, k in zip(bboxes, kpss)])
        face.kps = self._smooth(face.kps, face.bbox[2] - face.bbox[0])
        fake, M = self.swapper.get(frame, face, self.source_face, paste_back=False)
        original = cv2.warpAffine(frame, M, (fake.shape[1], fake.shape[0]),
                                  borderMode=cv2.BORDER_REPLICATE)
        return fake, original, M

    @staticmethod
    def _enhance(fake, original):
        """Aproxima o tom de pele ao da cena e devolve em 256px com mais nitidez."""
        size = fake.shape[0]
        center = slice(size // 5, size - size // 5)
        mean_f, std_f = cv2.meanStdDev(fake[center, center])
        mean_o, std_o = cv2.meanStdDev(original[center, center])
        gain = np.clip(std_o / np.maximum(std_f, 1.0), 0.85, 1.15)
        mean = mean_f + 0.6 * (mean_o - mean_f)
        out = (fake.astype(np.float32) - mean_f.reshape(1, 1, 3)) * gain.reshape(1, 1, 3)
        out = np.clip(out + mean.reshape(1, 1, 3), 0, 255).astype(np.uint8)
        out = cv2.resize(out, (size * 2, size * 2), interpolation=cv2.INTER_LANCZOS4)
        blur = cv2.GaussianBlur(out, (0, 0), 1.6)
        return cv2.addWeighted(out, 1.45, blur, -0.45, 0)

    def compose(self, frame, result):
        """Cola o rosto processando somente a regiao dele, nao o quadro inteiro."""
        if result is None:
            return frame
        fake, original, M = result
        fake = self._enhance(fake, original)
        size = fake.shape[0]
        # M leva o quadro para o rosto de 128px; ajusta para a versao ampliada.
        M = M * (size / 128.0)
        M[:, 2] += 0.5
        IM = cv2.invertAffineTransform(M)
        corners = np.array([[[0, 0], [size, 0], [size, size], [0, size]]], np.float32)
        pts = cv2.transform(corners, IM)[0]
        x0, y0 = np.maximum(np.floor(pts.min(axis=0)).astype(int) - 2, 0)
        x1, y1 = np.minimum(np.ceil(pts.max(axis=0)).astype(int) + 2,
                            [frame.shape[1], frame.shape[0]])
        if x1 <= x0 or y1 <= y0:
            return frame
        IM[:, 2] -= (x0, y0)
        roi_size = (int(x1 - x0), int(y1 - y0))
        warped = cv2.warpAffine(fake, IM, roi_size, flags=cv2.INTER_LINEAR,
                                borderMode=cv2.BORDER_REPLICATE)
        alpha = cv2.warpAffine(self._mask, IM, roi_size, borderValue=0)
        roi = frame[y0:y1, x0:x1]
        roi[:] = cv2.blendLinear(warped, roi, alpha, 1.0 - alpha)
        return frame

    def process(self, frame):
        return self.compose(frame, self.infer(frame))
