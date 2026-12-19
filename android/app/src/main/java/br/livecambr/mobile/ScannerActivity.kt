package br.livecambr.mobile

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.google.zxing.BarcodeFormat
import com.journeyapps.barcodescanner.BarcodeCallback
import com.journeyapps.barcodescanner.DecoratedBarcodeView
import com.journeyapps.barcodescanner.DefaultDecoderFactory

/** Leitor de QR Code proprio (so QR, sem texto de "codigo de barras"). */
class ScannerActivity : AppCompatActivity() {
    private lateinit var scanner: DecoratedBarcodeView

    private val askCamera = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) begin() else {
            Toast.makeText(this, "Permita a camera para ler o QR Code", Toast.LENGTH_LONG).show()
            finish()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_scanner)
        scanner = findViewById(R.id.scanner)
        scanner.setStatusText("")  // remove o texto padrao do ZXing
        scanner.barcodeView.decoderFactory = DefaultDecoderFactory(listOf(BarcodeFormat.QR_CODE))
        findViewById<android.view.View>(R.id.btnClose).setOnClickListener { finish() }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
            begin() else askCamera.launch(Manifest.permission.CAMERA)
    }

    private fun begin() {
        scanner.decodeSingle(BarcodeCallback { result ->
            setResult(RESULT_OK, Intent().putExtra("text", result.text))
            finish()
        })
        scanner.resume()
    }

    override fun onResume() {
        super.onResume()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
            scanner.resume()
    }

    override fun onPause() {
        scanner.pause()
        super.onPause()
    }
}
