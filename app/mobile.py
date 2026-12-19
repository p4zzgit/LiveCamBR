"""LiveCamBR Mobile: envia o video ja processado para o celular via WebRTC.

Servidor HTTP (sinalizacao) + WebRTC (video) + descoberta automatica por UDP.
Tudo roda numa thread propria com asyncio, separada da interface Qt.
"""
import asyncio, json, secrets, socket, threading, time

import cv2
import numpy as np
from aiohttp import web
from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from av import VideoFrame

HTTP_PORT = 8765
DISCOVERY_PORT = 8766
DISCOVERY_MAGIC = b"LIVECAMBR_DISCOVER"
MAX_VIEWERS = 2

VIEWER_HTML = """<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>LiveCamBR Mobile</title>
<style>body{margin:0;background:#000;color:#eee;font-family:sans-serif;text-align:center}
video{width:100%;max-height:80vh;background:#050505}button{font-size:18px;padding:12px 28px;margin:8px;
border:0;border-radius:10px;color:#fff;background:#7c3aed}#s{padding:6px;color:#8a8a8a}</style>
<video id=v autoplay playsinline muted></video><div id=s>Desconectado</div>
<button id=go>Iniciar</button><button id=no style="background:#444">Parar</button>
<script>
const tok=new URLSearchParams(location.search).get('token')||'';let pc=null;
const st=t=>document.getElementById('s').textContent=t;
async function start(){stop();pc=new RTCPeerConnection();pc.addTransceiver('video',{direction:'recvonly'});
pc.ontrack=e=>{v.srcObject=e.streams[0]};
pc.onconnectionstatechange=()=>st(pc.connectionState);
await pc.setLocalDescription(await pc.createOffer());
await new Promise(r=>{if(pc.iceGatheringState==='complete')r();else pc.onicegatheringstatechange=()=>pc.iceGatheringState==='complete'&&r()});
const r=await fetch('/api/offer',{method:'POST',headers:{'X-Token':tok,'Content-Type':'application/json'},
body:JSON.stringify({sdp:pc.localDescription.sdp,type:pc.localDescription.type})});
if(!r.ok){st('Recusado ('+r.status+')');return}
await pc.setRemoteDescription(await r.json())}
function stop(){if(pc){pc.close();pc=null}v.srcObject=null;st('Desconectado')}
go.onclick=start;no.onclick=stop;
</script>"""


def local_ips():
    """Enderecos IPv4 da rede local (o primeiro e o da rota padrao)."""
    ips = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # nao envia nada; so escolhe a interface
            ips.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.append(ip)
    except OSError:
        pass
    return ips


class FrameHub:
    """Guarda o quadro mais recente (BGR) vindo do Face Swap."""
    def __init__(self):
        self._lock = threading.Lock()
        self._frame = None
        self._stamp = 0.0

    def push(self, frame):
        with self._lock:
            self._frame = frame.copy()
            self._stamp = time.monotonic()

    def latest(self):
        with self._lock:
            return self._frame, self._stamp


class HubTrack(VideoStreamTrack):
    """Track WebRTC que le sempre o quadro mais recente do hub."""
    FPS = 30

    def __init__(self, hub):
        super().__init__()
        self.hub = hub
        self._waiting = None

    def _placeholder(self):
        if self._waiting is None:
            img = np.zeros((480, 854, 3), np.uint8)
            cv2.putText(img, "Aguardando a camera do LiveCamBR...", (90, 245),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.9, (200, 200, 200), 2, cv2.LINE_AA)
            self._waiting = img
        return self._waiting

    async def recv(self):
        pts, time_base = await self.next_timestamp()
        frame, stamp = self.hub.latest()
        if frame is None or time.monotonic() - stamp > 1.5:
            frame = self._placeholder()
        out = VideoFrame.from_ndarray(frame, format="bgr24")
        out.pts, out.time_base = pts, time_base
        return out


class _Discovery(asyncio.DatagramProtocol):
    def __init__(self, info):
        self.info = info

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if data.strip() == DISCOVERY_MAGIC:
            info = self.info() if callable(self.info) else self.info
            self.transport.sendto(json.dumps(info).encode(), addr)


class MobileServer:
    def __init__(self, token=None, port=HTTP_PORT):
        self.hub = FrameHub()
        self.port = port
        self.token = token or secrets.token_urlsafe(6)
        self.running = False
        self.error = None
        self._loop = None
        self._thread = None
        self._peers = set()
        self._ready = threading.Event()
        self._stop = None

    # ---- API usada pela interface ----
    @property
    def viewers(self):
        return sum(1 for p in list(self._peers) if p.connectionState == "connected")

    @property
    def wants_frames(self):
        return self.running and bool(self._peers)

    def push(self, frame):
        self.hub.push(frame)

    def connect_url(self):
        ip = (local_ips() or ["127.0.0.1"])[0]
        return f"livecambr://connect?host={ip}&port={self.port}&token={self.token}"

    def web_url(self):
        ip = (local_ips() or ["127.0.0.1"])[0]
        return f"http://{ip}:{self.port}/?token={self.token}"

    def new_token(self):
        self.token = secrets.token_urlsafe(6)
        return self.token

    def start(self):
        if self.running:
            return
        self.error = None
        self._ready.clear()
        self._thread = threading.Thread(target=self._thread_main, daemon=True)
        self._thread.start()
        self._ready.wait(10)
        if self.error:
            self.stop()
            raise RuntimeError(self.error)

    def stop(self):
        loop, stop = self._loop, self._stop
        if loop and stop and not loop.is_closed():
            loop.call_soon_threadsafe(stop.set)
        if self._thread:
            self._thread.join(5)
        self._thread = None
        self.running = False

    # ---- internos ----
    def _thread_main(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except Exception as e:  # porta ocupada etc.
            self.error = f"{type(e).__name__}: {e}"
        finally:
            self.running = False
            self._ready.set()
            self._loop.close()

    async def _serve(self):
        self._stop = asyncio.Event()
        app = web.Application()
        app.add_routes([web.get("/", self._page), web.get("/api/info", self._info),
                        web.post("/api/offer", self._offer),
                        web.post("/api/disconnect", self._disconnect)])
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", self.port).start()
        transport = None
        try:  # a descoberta e opcional: se a porta UDP estiver ocupada, segue sem ela
            transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: _Discovery(lambda: self._public_info),
                local_addr=("0.0.0.0", DISCOVERY_PORT), allow_broadcast=True)
        except OSError:
            pass
        self.running = True
        self._ready.set()
        await self._stop.wait()
        self.running = False
        if transport:
            transport.close()
        await asyncio.gather(*(p.close() for p in list(self._peers)), return_exceptions=True)
        self._peers.clear()
        await runner.cleanup()

    def _authorized(self, request):
        given = request.headers.get("X-Token") or request.query.get("token", "")
        return secrets.compare_digest(given, self.token)

    async def _page(self, request):
        return web.Response(text=VIEWER_HTML, content_type="text/html")

    @property
    def _public_info(self):
        # O token vai junto para o app achar o PC sem ler o QR Code (so na rede local).
        return {"app": "LiveCamBR", "name": socket.gethostname(),
                "port": self.port, "token": self.token}

    async def _info(self, request):
        return web.json_response({**self._public_info,
                                  "authorized": self._authorized(request),
                                  "viewers": self.viewers})

    async def _offer(self, request):
        if not self._authorized(request):
            return web.json_response({"error": "token invalido"}, status=401)
        params = await request.json()
        # Cada celular tem uma sessao: ao reconectar, a anterior mais antiga sai.
        while len(self._peers) >= MAX_VIEWERS:
            await min(self._peers, key=lambda p: getattr(p, "_t0", 0)).close()
            self._peers = {p for p in self._peers if p.connectionState != "closed"}
        pc = RTCPeerConnection()
        pc._t0 = time.monotonic()
        self._peers.add(pc)

        @pc.on("connectionstatechange")
        async def _changed():
            if pc.connectionState in ("failed", "closed", "disconnected"):
                self._peers.discard(pc)
                await pc.close()

        pc.addTrack(HubTrack(self.hub))
        await pc.setRemoteDescription(RTCSessionDescription(params["sdp"], params["type"]))
        await pc.setLocalDescription(await pc.createAnswer())
        return web.json_response({"sdp": pc.localDescription.sdp,
                                  "type": pc.localDescription.type})

    async def _disconnect(self, request):
        if not self._authorized(request):
            return web.json_response({"error": "token invalido"}, status=401)
        await asyncio.gather(*(p.close() for p in list(self._peers)), return_exceptions=True)
        self._peers.clear()
        return web.json_response({"ok": True})
