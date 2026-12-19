package br.livecambr.mobile

import android.net.Uri
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import org.json.JSONObject
import org.webrtc.*
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.HttpURLConnection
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
    private lateinit var placeholder: TextView
    private lateinit var btnStart: Button
    private lateinit var btnStop: Button

    private var eglBase: EglBase? = null
    private var factory: PeerConnectionFactory? = null
    private var pc: PeerConnection? = null
    @Volatile private var generation = 0  // invalida callbacks de conexoes antigas

    private val scan = registerForActivityResult(ScanContract()) { result ->
        val text = result.contents ?: return@registerForActivityResult
        val uri = Uri.parse(text)
        val host = uri.getQueryParameter("host")
        val port = uri.getQueryParameter("port")?.toIntOrNull()
        val token = uri.getQueryParameter("token")
        if (uri.scheme != "livecambr" || host == null || port == null || token == null) {
            setStatus("QR Code invalido (use o QR do LiveCamBR)")
        } else {
            prefs.edit().putString("host", host).putInt("port", port).putString("token", token).apply()
            setStatus("Pareado com $host. Toque em Iniciar.")
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        video = findViewById(R.id.video)
        status = findViewById(R.id.status)
        placeholder = findViewById(R.id.placeholder)
        btnStart = findViewById(R.id.btnStart)
        btnStop = findViewById(R.id.btnStop)

        eglBase = EglBase.create()
        video.init(eglBase!!.eglBaseContext, null)
        video.setScalingType(RendererCommon.ScalingType.SCALE_ASPECT_FIT)
        video.setEnableHardwareScaler(true)

        findViewById<Button>(R.id.btnQr).setOnClickListener {
            scan.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                .setPrompt("Aponte para o QR Code do LiveCamBR").setBeepEnabled(false)
                .setOrientationLocked(false))
        }
        findViewById<Button>(R.id.btnAuto).setOnClickListener { discover() }
        btnStart.setOnClickListener { startStream() }
        btnStop.setOnClickListener { stopStream("Transmissao interrompida") }
        btnStop.isEnabled = false

        val host = prefs.getString("host", null)
        setStatus(if (host == null) "Leia o QR Code do LiveCamBR para parear" else "PC salvo: $host")
    }

    // ---------- descoberta automatica ----------
    private fun discover() {
        if (prefs.getString("token", null) == null) {
            setStatus("Primeiro leia o QR Code uma vez para parear")
            return
        }
        setStatus("Procurando o LiveCamBR na rede...")
        Thread {
            var found: Pair<String, Int>? = null
            try {
                DatagramSocket().use { s ->
                    s.broadcast = true
                    s.soTimeout = 1500
                    val msg = "LIVECAMBR_DISCOVER".toByteArray()
                    repeat(3) {  // UDP pode perder pacotes
                        s.send(DatagramPacket(msg, msg.size, InetAddress.getByName("255.255.255.255"), 8766))
                        try {
                            val buf = ByteArray(512)
                            val reply = DatagramPacket(buf, buf.size)
                            s.receive(reply)
                            val json = JSONObject(String(reply.data, 0, reply.length))
                            if (json.optString("app") == "LiveCamBR") {
                                found = reply.address.hostAddress!! to json.getInt("port")
                                return@use
                            }
                        } catch (_: SocketTimeoutException) { }
                    }
                }
            } catch (e: Exception) { /* sem rede */ }
            runOnUiThread {
                val f = found
                if (f == null) setStatus("Nao encontrei o PC. Ative o servidor no LiveCamBR (mesmo Wi-Fi).")
                else {
                    prefs.edit().putString("host", f.first).putInt("port", f.second).apply()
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
        btnStart.isEnabled = false
        btnStop.isEnabled = true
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
                            setStatus("Ao vivo")
                        }
                        PeerConnection.PeerConnectionState.FAILED,
                        PeerConnection.PeerConnectionState.DISCONNECTED ->
                            stopStream("Conexao perdida. Toque em Iniciar para tentar de novo.")
                        else -> {}
                    }
                }
            }
            override fun onTrack(transceiver: RtpTransceiver) {
                val track = transceiver.receiver.track()
                if (track is VideoTrack) runOnUiThread { track.addSink(video) }
            }
        })
        if (connection == null) { stopStream("Falha ao criar a conexao WebRTC"); return }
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
        if (gen == generation) runOnUiThread { stopStream(message) }
    }

    private fun stopStream(message: String?) {
        generation++
        pc?.let { it.close(); it.dispose() }
        pc = null
        video.clearImage()
        placeholder.visibility = View.VISIBLE
        btnStart.isEnabled = true
        btnStop.isEnabled = false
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
