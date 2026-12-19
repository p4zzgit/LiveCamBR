package br.livecambr.mobile

import android.content.Intent
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.Uri
import androidx.activity.result.contract.ActivityResultContracts
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import android.widget.ImageView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import org.json.JSONObject
import org.webrtc.*
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.InetAddress
import java.net.SocketTimeoutException
import java.net.URL

/**
 * LiveCamBR Mobile: recebe por WebRTC o video processado pelo LiveCamBR no PC.
 * Pareamento: QR Code (host + porta + token). Depois, "Buscar PC" acha o servidor
 * sozinho por broadcast UDP e reutiliza o token salvo.
 */
class MainActivity : AppCompatActivity() {

    private val prefs by lazy { getSharedPreferences("livecambr", MODE_PRIVATE) }
    private lateinit var video: SurfaceViewRenderer
    private lateinit var status: TextView
    private lateinit var placeholder: View
    private lateinit var btnMain: View
    private lateinit var btnMainText: TextView
    private lateinit var btnMainIcon: ImageView
    private lateinit var hint: TextView
    private lateinit var pcName: TextView
    private lateinit var stateText: TextView
    private lateinit var dot: View
    private lateinit var liveBadge: View
    private var fullscreen = false
    private enum class UiState { IDLE, CONNECTING, LIVE, ERROR }

    private var eglBase: EglBase? = null
    private var factory: PeerConnectionFactory? = null
    private var pc: PeerConnection? = null
    @Volatile private var generation = 0  // invalida callbacks de conexoes antigas

    private val scan = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val text = result.data?.getStringExtra("text") ?: return@registerForActivityResult
        val uri = Uri.parse(text)
        val host = uri.getQueryParameter("host")
        val port = uri.getQueryParameter("port")?.toIntOrNull()
        val token = uri.getQueryParameter("token")
        if (uri.scheme != "livecambr" || host == null || port == null || token == null) {
            setStatus("QR Code invalido (use o QR do LiveCamBR)")
        } else {
            prefs.edit().putString("host", host).putInt("port", port).putString("token", token).apply()
            refreshPc()
            setStatus("Pareado com $host. Toque em Iniciar transmissão.")
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        // Android 15 desenha por baixo das barras do sistema: afasta o conteudo delas
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.root)) { v, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }
        video = findViewById(R.id.video)
        status = findViewById(R.id.status)
        placeholder = findViewById(R.id.placeholder)
        btnMain = findViewById(R.id.btnMain)
        btnMainText = findViewById(R.id.btnMainText)
        btnMainIcon = findViewById(R.id.btnMainIcon)
        hint = findViewById(R.id.hint)
        pcName = findViewById(R.id.pcName)
        stateText = findViewById(R.id.stateText)
        dot = findViewById(R.id.dot)
        liveBadge = findViewById(R.id.liveBadge)

        eglBase = EglBase.create()
        video.init(eglBase!!.eglBaseContext, null)
        video.setScalingType(RendererCommon.ScalingType.SCALE_ASPECT_FIT)
        video.setEnableHardwareScaler(true)

        findViewById<View>(R.id.btnQr).setOnClickListener {
            scan.launch(Intent(this, ScannerActivity::class.java))
        }
        findViewById<View>(R.id.btnAuto).setOnClickListener { discover() }
        btnMain.setOnClickListener {
            if (pc != null) stopStream("Transmissão interrompida") else startStream()
        }
        findViewById<View>(R.id.btnFull).setOnClickListener { setFullscreen(true) }
        video.setOnClickListener { if (fullscreen) setFullscreen(false) }
        placeholder.setOnClickListener { if (fullscreen) setFullscreen(false) }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (fullscreen) setFullscreen(false) else { isEnabled = false; onBackPressedDispatcher.onBackPressed() }
            }
        })
        refreshPc()
        setUi(UiState.IDLE)
        val host = prefs.getString("host", null)
        setStatus(if (host == null) "Toque em Buscar PC ou leia o QR Code" else "Pronto para conectar")
    }

    /** Tela cheia: so o video, sem barras do sistema nem controles. Toque ou "voltar" para sair. */
    private fun setFullscreen(on: Boolean) {
        fullscreen = on
        val gone = if (on) View.GONE else View.VISIBLE
        for (id in intArrayOf(R.id.header, R.id.controls, R.id.btnFull)) findViewById<View>(id).visibility = gone
        if (on) liveBadge.visibility = View.GONE else if (pc != null && stateText.text == "Ao vivo") liveBadge.visibility = View.VISIBLE
        WindowCompat.setDecorFitsSystemWindows(window, !on)
        val bars = WindowCompat.getInsetsController(window, window.decorView)
        bars.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        if (on) {
            bars.hide(WindowInsetsCompat.Type.systemBars())
            Toast.makeText(this, "Toque na tela para sair", Toast.LENGTH_SHORT).show()
        } else bars.show(WindowInsetsCompat.Type.systemBars())
    }

    private fun refreshPc() {
        val host = prefs.getString("host", null)
        pcName.text = if (host == null) "Nenhum PC pareado" else "$host:${prefs.getInt("port", 8765)}"
        hint.text = if (host == null) "Toque em \"Buscar PC\" (ou leia o QR Code)\npara parear com o LiveCamBR do PC"
                    else "Toque em \"Iniciar transmissão\" para\nreceber o vídeo do PC"
    }

    private fun setUi(state: UiState) {
        val (label, color) = when (state) {
            UiState.IDLE -> "Desconectado" to "#6B7280"
            UiState.CONNECTING -> "Conectando" to "#F59E0B"
            UiState.LIVE -> "Ao vivo" to "#22C55E"
            UiState.ERROR -> "Erro" to "#EF4444"
        }
        stateText.text = label
        (dot.background.mutate() as GradientDrawable).setColor(Color.parseColor(color))
        liveBadge.visibility = if (state == UiState.LIVE) View.VISIBLE else View.GONE
        val running = state == UiState.CONNECTING || state == UiState.LIVE
        btnMain.setBackgroundResource(if (running) R.drawable.btn_danger else R.drawable.btn_primary)
        val fg = Color.parseColor(if (running) "#FCA5A5" else "#FFFFFF")
        btnMainText.setTextColor(fg)
        btnMainText.text = when (state) {
            UiState.CONNECTING -> "Cancelar"
            UiState.LIVE -> "Parar transmissão"
            else -> "Iniciar transmissão"
        }
        btnMainIcon.setImageResource(if (running) R.drawable.ic_stop else R.drawable.ic_play)
        btnMainIcon.imageTintList = android.content.res.ColorStateList.valueOf(fg)
    }

    // ---------- descoberta automatica ----------
    private class Lan(val network: Network?, val ip: String?, val prefix: Int)

    /** Rede Wi-Fi/Ethernet atual (mesmo com dados moveis ligados) e o IP do celular nela. */
    @Suppress("DEPRECATION")
    private fun currentLan(): Lan {
        val cm = getSystemService(CONNECTIVITY_SERVICE) as ConnectivityManager
        val net = cm.allNetworks.firstOrNull {
            cm.getNetworkCapabilities(it)?.let { c ->
                c.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) || c.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)
            } == true
        } ?: cm.activeNetwork
        val addr = net?.let { cm.getLinkProperties(it) }?.linkAddresses?.firstOrNull { it.address is Inet4Address }
        return Lan(net, addr?.address?.hostAddress, addr?.prefixLength ?: 24)
    }

    private fun parseReply(text: String): Int? = try {
        val json = JSONObject(text)
        if (json.optString("app") == "LiveCamBR") {
            json.optString("token").takeIf { it.isNotEmpty() }?.let { prefs.edit().putString("token", it).apply() }
            json.optInt("port", prefs.getInt("port", 8765))
        } else null
    } catch (_: Exception) { null }

    /** Pergunta por broadcast UDP (geral e da sub-rede). Responde (ip, porta) do PC. */
    private fun udpDiscover(lan: Lan): Pair<String, Int>? {
        try {
            DatagramSocket().use { s ->
                s.broadcast = true
                s.soTimeout = 400
                try { lan.network?.bindSocket(s) } catch (_: Exception) { }
                val msg = "LIVECAMBR_DISCOVER".toByteArray()
                val targets = mutableListOf("255.255.255.255")
                lan.ip?.let { ip ->
                    val v = ip.split(".").map { it.toInt() }
                    val mask = if (lan.prefix in 1..31) (-1 shl (32 - lan.prefix)) else -256
                    val ipInt = (v[0] shl 24) or (v[1] shl 16) or (v[2] shl 8) or v[3]
                    val b = ipInt or mask.inv()
                    targets.add("${(b ushr 24) and 255}.${(b ushr 16) and 255}.${(b ushr 8) and 255}.${b and 255}")
                }
                repeat(4) {  // UDP pode perder pacotes
                    for (t in targets) try {
                        s.send(DatagramPacket(msg, msg.size, InetAddress.getByName(t), 8766))
                    } catch (_: Exception) { }
                    val end = System.currentTimeMillis() + 700
                    while (System.currentTimeMillis() < end) {
                        try {
                            val buf = ByteArray(512)
                            val reply = DatagramPacket(buf, buf.size)
                            s.receive(reply)
                            val port = parseReply(String(reply.data, 0, reply.length))
                            if (port != null) return reply.address.hostAddress!! to port
                        } catch (_: SocketTimeoutException) { }
                    }
                }
            }
        } catch (_: Exception) { }
        return null
    }

    /** Testa se ha um LiveCamBR em host:porta (GET /api/info). */
    private fun probe(host: String, port: Int, lan: Lan?, timeout: Int): Boolean = try {
        val url = URL("http://$host:$port/api/info")
        val http = (lan?.network?.openConnection(url) ?: url.openConnection()) as HttpURLConnection
        http.connectTimeout = timeout
        http.readTimeout = timeout + 400
        val ok = http.responseCode == 200 && parseReply(http.inputStream.bufferedReader().readText()) != null
        http.disconnect()
        ok
    } catch (_: Exception) { false }

    /** Varre a sub-rede (e o endereco do PC visto pelo emulador) procurando o servidor. */
    private fun scanLan(lan: Lan, port: Int): String? {
        val hosts = linkedSetOf<String>()
        prefs.getString("host", null)?.let { hosts.add(it) }
        hosts.add("10.0.2.2")  // PC visto de dentro do emulador (BlueStacks/AVD)
        lan.ip?.let { ip ->
            val p = ip.split(".")
            if (p.size == 4) {
                val base = "${p[0]}.${p[1]}.${p[2]}."
                if (lan.prefix >= 24) {
                    val v = p.map { it.toInt() }
                    val ipInt = (v[0] shl 24) or (v[1] shl 16) or (v[2] shl 8) or v[3]
                    val mask = if (lan.prefix >= 31) -1 else (-1 shl (32 - lan.prefix))
                    val first = (ipInt and mask) + 1
                    val last = (ipInt and mask) or mask.inv()
                    for (x in first until last) hosts.add("${(x ushr 24) and 255}.${(x ushr 16) and 255}.${(x ushr 8) and 255}.${x and 255}")
                } else for (i in 1..254) hosts.add(base + i)
                hosts.remove(ip)
            }
        }
        val pool = java.util.concurrent.Executors.newFixedThreadPool(48)
        try {
            val tasks = hosts.map { h -> java.util.concurrent.Callable { if (probe(h, port, lan, 450)) h else null } }
            for (f in pool.invokeAll(tasks, 12, java.util.concurrent.TimeUnit.SECONDS)) {
                try { f.get()?.let { return it } } catch (_: Exception) { }
            }
        } finally { pool.shutdownNow() }
        return null
    }

    private fun discover() {
        setStatus("Procurando o LiveCamBR na rede...")
        findViewById<View>(R.id.btnAuto).isEnabled = false
        Thread {
            val lan = currentLan()
            val port0 = prefs.getInt("port", 8765)
            var found: Pair<String, Int>? = udpDiscover(lan)
            if (found == null) {
                runOnUiThread { setStatus("Varrendo a rede (pode levar alguns segundos)...") }
                scanLan(lan, port0)?.let { found = it to port0 }
            }
            runOnUiThread {
                findViewById<View>(R.id.btnAuto).isEnabled = true
                val f = found
                if (f == null) setStatus("Nao encontrei o PC. Ative o servidor no LiveCamBR, use o mesmo Wi-Fi e libere o app no Firewall do Windows.")
                else {
                    prefs.edit().putString("host", f.first).putInt("port", f.second).apply()
                    refreshPc()
                    setStatus("PC encontrado: ${f.first}. Conectando...")
                    startStream()
                }
            }
        }.start()
    }

    // ---------- WebRTC ----------
    private fun ensureFactory(): PeerConnectionFactory {
        factory?.let { return it }
        PeerConnectionFactory.initialize(
            PeerConnectionFactory.InitializationOptions.builder(applicationContext).createInitializationOptions())
        val egl = eglBase!!.eglBaseContext
        return PeerConnectionFactory.builder()
            .setVideoDecoderFactory(DefaultVideoDecoderFactory(egl))
            .setVideoEncoderFactory(DefaultVideoEncoderFactory(egl, true, true))
            .createPeerConnectionFactory().also { factory = it }
    }

    private fun startStream() {
        val host = prefs.getString("host", null)
        val port = prefs.getInt("port", 8765)
        val token = prefs.getString("token", null)
        if (host == null || token == null) {
            setStatus("Leia o QR Code do LiveCamBR para parear")
            return
        }
        stopStream(null)
        val gen = ++generation
        setUi(UiState.CONNECTING)
        setStatus("Conectando a $host...")

        val config = PeerConnection.RTCConfiguration(emptyList()).apply {
            sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN  // Wi-Fi local: sem STUN/TURN
        }
        val gathered = java.util.concurrent.CountDownLatch(1)
        val connection = ensureFactory().createPeerConnection(config, object : PeerConnectionObserverAdapter() {
            override fun onIceGatheringChange(state: PeerConnection.IceGatheringState) {
                if (state == PeerConnection.IceGatheringState.COMPLETE) gathered.countDown()
            }
            override fun onConnectionChange(state: PeerConnection.PeerConnectionState) {
                if (gen != generation) return
                runOnUiThread {
                    when (state) {
                        PeerConnection.PeerConnectionState.CONNECTED -> {
                            placeholder.visibility = View.GONE
                            setUi(UiState.LIVE)
                            setStatus("Recebendo vídeo do LiveCamBR")
                        }
                        PeerConnection.PeerConnectionState.FAILED,
                        PeerConnection.PeerConnectionState.DISCONNECTED ->
                            stopStream("Conexão perdida. Toque em Iniciar para tentar de novo.", true)
                        else -> {}
                    }
                }
            }
            override fun onTrack(transceiver: RtpTransceiver) {
                val track = transceiver.receiver.track()
                if (track is VideoTrack) runOnUiThread { track.addSink(video) }
            }
        })
        if (connection == null) { stopStream("Falha ao criar a conexão WebRTC", true); return }
        pc = connection
        connection.addTransceiver(MediaStreamTrack.MediaType.MEDIA_TYPE_VIDEO,
            RtpTransceiver.RtpTransceiverInit(RtpTransceiver.RtpTransceiverDirection.RECV_ONLY))

        connection.createOffer(object : SdpAdapter() {
            override fun onCreateSuccess(desc: SessionDescription) {
                connection.setLocalDescription(object : SdpAdapter() {
                    override fun onSetSuccess() {
                        Thread { signal(connection, gen, host, port, token, gathered) }.start()
                    }
                    override fun onSetFailure(e: String?) = fail(gen, "Erro WebRTC: $e")
                }, desc)
            }
            override fun onCreateFailure(e: String?) = fail(gen, "Erro WebRTC: $e")
        }, MediaConstraints())
    }

    /** Troca de SDP com o PC (sem trickle ICE: espera os candidatos antes de enviar). */
    private fun signal(connection: PeerConnection, gen: Int, host: String, port: Int, token: String,
                       gathered: java.util.concurrent.CountDownLatch) {
        try {
            gathered.await(3, java.util.concurrent.TimeUnit.SECONDS)
            val local = connection.localDescription
            val http = URL("http://$host:$port/api/offer").openConnection() as HttpURLConnection
            http.requestMethod = "POST"
            http.connectTimeout = 5000
            http.readTimeout = 10000
            http.doOutput = true
            http.setRequestProperty("Content-Type", "application/json")
            http.setRequestProperty("X-Token", token)
            http.outputStream.use {
                it.write(JSONObject().put("sdp", local.description).put("type", "offer").toString().toByteArray())
            }
            if (http.responseCode == 401) { fail(gen, "Codigo recusado. Leia o QR Code de novo."); return }
            if (http.responseCode != 200) { fail(gen, "PC respondeu ${http.responseCode}"); return }
            val answer = JSONObject(http.inputStream.bufferedReader().readText())
            if (gen != generation) return
            connection.setRemoteDescription(object : SdpAdapter() {
                override fun onSetFailure(e: String?) = fail(gen, "Erro WebRTC: $e")
            }, SessionDescription(SessionDescription.Type.ANSWER, answer.getString("sdp")))
        } catch (e: Exception) {
            fail(gen, "Nao foi possivel falar com o PC ($host). Servidor ativo? Mesmo Wi-Fi? Firewall?")
        }
    }

    private fun fail(gen: Int, message: String) {
        if (gen == generation) runOnUiThread { stopStream(message, true) }
    }

    private fun stopStream(message: String?, error: Boolean = false) {
        generation++
        pc?.let { it.close(); it.dispose() }
        pc = null
        video.clearImage()
        placeholder.visibility = View.VISIBLE
        if (fullscreen) setFullscreen(false)
        setUi(if (error) UiState.ERROR else UiState.IDLE)
        if (message != null) setStatus(message)
    }

    private fun setStatus(text: String) { status.text = "Status: $text" }

    override fun onDestroy() {
        stopStream(null)
        video.release()
        factory?.dispose()
        eglBase?.release()
        super.onDestroy()
    }
}

/** Observer com implementacoes vazias para os metodos que o app nao usa. */
open class PeerConnectionObserverAdapter : PeerConnection.Observer {
    override fun onSignalingChange(p0: PeerConnection.SignalingState?) {}
    override fun onIceConnectionChange(p0: PeerConnection.IceConnectionState?) {}
    override fun onIceConnectionReceivingChange(p0: Boolean) {}
    override fun onIceGatheringChange(p0: PeerConnection.IceGatheringState) {}
    override fun onIceCandidate(p0: IceCandidate?) {}
    override fun onIceCandidatesRemoved(p0: Array<out IceCandidate>?) {}
    override fun onAddStream(p0: MediaStream?) {}
    override fun onRemoveStream(p0: MediaStream?) {}
    override fun onDataChannel(p0: DataChannel?) {}
    override fun onRenegotiationNeeded() {}
}

open class SdpAdapter : SdpObserver {
    override fun onCreateSuccess(desc: SessionDescription) {}
    override fun onSetSuccess() {}
    override fun onCreateFailure(e: String?) {}
    override fun onSetFailure(e: String?) {}
}
