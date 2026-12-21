package com.example.hubapp

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.example.hubapp.databinding.ActivityMainBinding
import com.example.hubapp.model.BtDevice
import com.example.hubapp.model.ConnectionState
import com.example.hubapp.model.DownloadedFile
import com.example.hubapp.model.HubActivity
import com.example.hubapp.model.HubStatus
import com.example.hubapp.viewmodel.HubViewModel
import com.google.android.material.button.MaterialButton
import com.google.android.material.chip.Chip
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import kotlinx.coroutines.launch

class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private val viewModel: HubViewModel by viewModels()

    private var devicesList: List<BtDevice> = emptyList()

    private val bluetoothPermissionLauncher =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { permissions ->
            val allGranted = permissions.entries.all { it.value }
            if (allGranted) {
                viewModel.loadPairedDevices()
            } else {
                Toast.makeText(this, "Bluetooth permissions are required to connect to Raspberry Pi", Toast.LENGTH_LONG).show()
            }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        setupListeners()
        observeViewModel()
        checkAndRequestPermissions()
    }

    private fun checkAndRequestPermissions() {
        val permissionsToRequest = mutableListOf<String>()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
                permissionsToRequest.add(Manifest.permission.BLUETOOTH_CONNECT)
            }
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_SCAN) != PackageManager.PERMISSION_GRANTED) {
                permissionsToRequest.add(Manifest.permission.BLUETOOTH_SCAN)
            }
        } else {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
                permissionsToRequest.add(Manifest.permission.ACCESS_FINE_LOCATION)
            }
        }

        if (permissionsToRequest.isNotEmpty()) {
            bluetoothPermissionLauncher.launch(permissionsToRequest.toTypedArray())
        } else {
            viewModel.loadPairedDevices()
        }
    }

    private fun setupListeners() {
        binding.btnConnect.setOnClickListener {
            viewModel.connectToSelectedDevice()
        }

        binding.btnDisconnect.setOnClickListener {
            viewModel.disconnect()
        }

        binding.btnRefreshDevices.setOnClickListener {
            checkAndRequestPermissions()
        }

        binding.btnRefreshDownloads.setOnClickListener {
            viewModel.listDownloads()
        }

        binding.btnClearAllDownloads.setOnClickListener {
            showClearAllDownloadsDialog()
        }

        binding.btnScanWifi.setOnClickListener {
            viewModel.scanWifi()
            Toast.makeText(this, "Scanning Wi-Fi networks on Pi...", Toast.LENGTH_SHORT).show()
        }

        binding.btnConnectWifi.setOnClickListener {
            val selectedItem = binding.spinnerWifiNetworks.selectedItem?.toString() ?: ""
            val selectedSsid = selectedItem.split(" (").firstOrNull()?.trim() ?: ""
            val password = binding.etWifiPassword.text?.toString() ?: ""

            if (selectedSsid.isNotBlank() && selectedSsid != "No Wi-Fi networks scanned yet") {
                viewModel.connectWifi(selectedSsid, password)
                Toast.makeText(this, "Connecting Pi to Wi-Fi '$selectedSsid'...", Toast.LENGTH_SHORT).show()
            } else {
                Toast.makeText(this, "Scan and select a Wi-Fi network first", Toast.LENGTH_SHORT).show()
            }
        }

        binding.btnUploadCloudflare.setOnClickListener {
            viewModel.uploadToCloudflare()
            Toast.makeText(this, "Uploading downloads folder to Cloudflare R2...", Toast.LENGTH_SHORT).show()
        }

        binding.btnConfigCloudflare.setOnClickListener {
            showCloudflareConfigDialog()
        }

        binding.btnStartRecording.setOnClickListener {
            viewModel.startRecording()
        }

        binding.btnStopRecording.setOnClickListener {
            viewModel.stopRecording()
        }

        binding.btnSendData.setOnClickListener {
            viewModel.sendData()
        }

        binding.btnCancelTransfer.setOnClickListener {
            viewModel.cancelTransfer()
        }

        binding.btnShutdownHub.setOnClickListener {
            showShutdownConfirmationDialog()
        }

        binding.btnRefreshSlaves.setOnClickListener {
            viewModel.refreshSlaves()
        }

        binding.btnDismissError.setOnClickListener {
            viewModel.dismissError()
        }

        binding.spinnerDevices.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                if (position in devicesList.indices) {
                    viewModel.selectDevice(devicesList[position])
                }
            }

            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }
    }

    private fun observeViewModel() {
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch {
                    viewModel.pairedDevices.collect { devices ->
                        devicesList = devices
                        val deviceNames = devices.map { "${it.name} (${it.address})" }
                        val adapter = ArrayAdapter(
                            this@MainActivity,
                            android.R.layout.simple_spinner_dropdown_item,
                            if (deviceNames.isEmpty()) listOf("No paired Bluetooth devices found") else deviceNames
                        )
                        binding.spinnerDevices.adapter = adapter

                        if (devices.isNotEmpty() && viewModel.selectedDevice.value == null) {
                            viewModel.selectDevice(devices.first())
                        }
                    }
                }

                launch {
                    viewModel.connectionState.collect { state ->
                        updateConnectionUi(state)
                    }
                }

                launch {
                    viewModel.hubStatus.collect { status ->
                        updateHubStatusUi(status)
                    }
                }

                launch {
                    viewModel.downloadedFiles.collect { files ->
                        updateDownloadedFilesUi(files)
                    }
                }

                launch {
                    viewModel.fileOperationResult.collect { result ->
                        if (!result.isNullOrBlank()) {
                            Toast.makeText(this@MainActivity, result, Toast.LENGTH_SHORT).show()
                            viewModel.clearFileOperationResult()
                        }
                    }
                }

                launch {
                    viewModel.wifiNetworks.collect { networks ->
                        val netNames = networks.map { "${it.ssid} (${it.signal}% | ${it.security})" }
                        val adapter = ArrayAdapter(
                            this@MainActivity,
                            android.R.layout.simple_spinner_dropdown_item,
                            if (netNames.isEmpty()) listOf("No Wi-Fi networks scanned yet") else netNames
                        )
                        binding.spinnerWifiNetworks.adapter = adapter
                    }
                }

                launch {
                    viewModel.wifiConnectResult.collect { result ->
                        if (!result.isNullOrBlank()) {
                            Toast.makeText(this@MainActivity, result, Toast.LENGTH_LONG).show()
                            viewModel.clearWifiResult()
                        }
                    }
                }

                launch {
                    viewModel.cloudflareResult.collect { result ->
                        if (!result.isNullOrBlank()) {
                            Toast.makeText(this@MainActivity, result, Toast.LENGTH_LONG).show()
                            viewModel.clearCloudflareResult()
                        }
                    }
                }

                launch {
                    viewModel.errorMessage.collect { error ->
                        updateErrorUi(error, viewModel.hubStatus.value.lastError)
                    }
                }
            }
        }
    }

    private fun updateConnectionUi(state: ConnectionState) {
        when (state) {
            ConnectionState.DISCONNECTED -> {
                binding.chipConnectionState.text = "Disconnected"
                binding.chipConnectionState.setChipBackgroundColorResource(R.color.status_disconnected)
                binding.btnConnect.isEnabled = true
                binding.btnDisconnect.isEnabled = false
                binding.spinnerDevices.isEnabled = true
            }
            ConnectionState.CONNECTING -> {
                binding.chipConnectionState.text = "Connecting…"
                binding.chipConnectionState.setChipBackgroundColorResource(R.color.status_recording)
                binding.btnConnect.isEnabled = false
                binding.btnDisconnect.isEnabled = false
                binding.spinnerDevices.isEnabled = false
            }
            ConnectionState.CONNECTED -> {
                binding.chipConnectionState.text = "Connected"
                binding.chipConnectionState.setChipBackgroundColorResource(R.color.status_standby)
                binding.btnConnect.isEnabled = false
                binding.btnDisconnect.isEnabled = true
                binding.spinnerDevices.isEnabled = false
            }
            ConnectionState.ERROR -> {
                binding.chipConnectionState.text = "Connection Error"
                binding.chipConnectionState.setChipBackgroundColorResource(R.color.status_error)
                binding.btnConnect.isEnabled = true
                binding.btnDisconnect.isEnabled = false
                binding.spinnerDevices.isEnabled = true
            }
        }
    }

    private fun updateHubStatusUi(status: HubStatus) {
        val isConnected = viewModel.connectionState.value == ConnectionState.CONNECTED

        // Update Activity Badge & Description
        when (status.activity) {
            HubActivity.STANDBY -> {
                binding.tvActivityBadge.text = "STANDBY"
                binding.tvActivityBadge.setBackgroundResource(R.color.status_standby)
                binding.tvActivityDescription.text = "Hub is idling in standby. Ready for recording or transfer."
            }
            HubActivity.DATA_READ -> {
                binding.tvActivityBadge.text = "DATA READ (RECORDING)"
                binding.tvActivityBadge.setBackgroundResource(R.color.status_recording)
                binding.tvActivityDescription.text = "Sensor nodes are actively sampling and recording data."
            }
            HubActivity.DATA_TRANSFER -> {
                binding.tvActivityBadge.text = "DATA TRANSFER"
                binding.tvActivityBadge.setBackgroundResource(R.color.status_transfer)
                binding.tvActivityDescription.text = "Transferring data files from connected sensor nodes..."
            }
            HubActivity.ERROR -> {
                binding.tvActivityBadge.text = "HUB ERROR"
                binding.tvActivityBadge.setBackgroundResource(R.color.status_error)
                binding.tvActivityDescription.text = status.lastError ?: "An error occurred on the hub."
            }
            HubActivity.UNKNOWN -> {
                binding.tvActivityBadge.text = "UNKNOWN"
                binding.tvActivityBadge.setBackgroundResource(R.color.status_disconnected)
                binding.tvActivityDescription.text = "Hub state unknown."
            }
        }

        // Update Wi-Fi Status Summary Card
        val wifi = status.wifiStatus
        if (wifi.isConnected) {
            binding.tvWifiStatusSummary.text = "Wi-Fi: Connected to '${wifi.ssid ?: "Network"}' | IP: ${wifi.ipAddress ?: "Active"}"
            binding.tvWifiStatusSummary.setTextColor(ContextCompat.getColor(this, R.color.status_standby))
        } else {
            binding.tvWifiStatusSummary.text = "Wi-Fi: Disconnected"
            binding.tvWifiStatusSummary.setTextColor(ContextCompat.getColor(this, R.color.status_disconnected))
        }

        binding.btnScanWifi.isEnabled = isConnected
        binding.btnConnectWifi.isEnabled = isConnected

        // Cloudflare R2 controls
        val recording = status.isRecordingActive || status.activity == HubActivity.DATA_READ
        val transferring = status.isTransferActive || status.activity == HubActivity.DATA_TRANSFER

        binding.btnUploadCloudflare.isEnabled = isConnected && !recording && !transferring
        binding.btnConfigCloudflare.isEnabled = isConnected

        // Downloads controls
        binding.btnRefreshDownloads.isEnabled = isConnected
        binding.btnClearAllDownloads.isEnabled = isConnected && viewModel.downloadedFiles.value.isNotEmpty()

        // Update Sensor Nodes List
        binding.chipGroupNodes.removeAllViews()
        if (status.slaves.isEmpty()) {
            binding.tvNodesSummary.text = if (isConnected) "No sensor nodes detected on I2C bus" else "Connect to Pi to view sensor nodes"
        } else {
            binding.tvNodesSummary.text = "${status.slaves.size} Sensor Node(s) Connected:"
            for (slave in status.slaves) {
                val chip = Chip(this).apply {
                    text = "Node $slave"
                    isClickable = false
                    setChipBackgroundColorResource(R.color.chip_background)
                }
                binding.chipGroupNodes.addView(chip)
            }
        }

        // Button Enabled/Disabled States based on active state & connection
        binding.btnStartRecording.isEnabled = isConnected && !recording && !transferring
        binding.btnStopRecording.isEnabled = isConnected && recording && !transferring
        binding.btnSendData.isEnabled = isConnected && !recording && !transferring
        binding.btnRefreshSlaves.isEnabled = isConnected && !transferring
        binding.btnShutdownHub.isEnabled = isConnected && !recording && !transferring

        if (transferring) {
            binding.btnSendData.visibility = View.GONE
            binding.btnCancelTransfer.visibility = View.VISIBLE
            binding.btnCancelTransfer.isEnabled = isConnected
        } else {
            binding.btnSendData.visibility = View.VISIBLE
            binding.btnCancelTransfer.visibility = View.GONE
        }
    }

    private fun updateDownloadedFilesUi(files: List<DownloadedFile>) {
        binding.containerDownloadedFiles.removeAllViews()
        val isConnected = viewModel.connectionState.value == ConnectionState.CONNECTED

        if (files.isEmpty()) {
            binding.tvDownloadsSummary.text = if (isConnected) "No stored reading files found in /downloads" else "Connect to Pi to view stored readings"
            binding.btnClearAllDownloads.isEnabled = false
        } else {
            val totalSize = files.sumOf { it.sizeBytes }
            val formattedTotal = if (totalSize < 1024) "$totalSize B" else if (totalSize < 1024 * 1024) String.format("%.1f KB", totalSize / 1024.0) else String.format("%.1f MB", totalSize / (1024.0 * 1024.0))
            binding.tvDownloadsSummary.text = "${files.size} file(s) stored ($formattedTotal):"
            binding.btnClearAllDownloads.isEnabled = isConnected

            for (file in files) {
                val row = LinearLayout(this).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(0, 12, 0, 12)
                }

                val infoLayout = LinearLayout(this).apply {
                    orientation = LinearLayout.VERTICAL
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.0f)
                }

                val tvName = TextView(this).apply {
                    text = file.relativePath
                    textSize = 14f
                    setTypeface(null, Typeface.BOLD)
                    setTextColor(ContextCompat.getColor(this@MainActivity, R.color.black))
                }

                val tvDetails = TextView(this).apply {
                    text = "Size: ${file.formattedSize}"
                    textSize = 12f
                    setTextColor(ContextCompat.getColor(this@MainActivity, R.color.status_disconnected))
                }

                infoLayout.addView(tvName)
                infoLayout.addView(tvDetails)

                val btnDelete = MaterialButton(this, null, com.google.android.material.R.attr.borderlessButtonStyle).apply {
                    text = "Delete"
                    setTextColor(ContextCompat.getColor(this@MainActivity, R.color.status_error))
                    isEnabled = isConnected
                    setOnClickListener {
                        showDeleteSingleFileConfirmationDialog(file.relativePath)
                    }
                }

                row.addView(infoLayout)
                row.addView(btnDelete)
                binding.containerDownloadedFiles.addView(row)
            }
        }
    }

    private fun showDeleteSingleFileConfirmationDialog(relativePath: String) {
        MaterialAlertDialogBuilder(this)
            .setTitle("Delete File?")
            .setMessage("Are you sure you want to delete '$relativePath' from the Raspberry Pi?")
            .setIcon(android.R.drawable.ic_dialog_alert)
            .setPositiveButton("Delete") { dialog, _ ->
                viewModel.deleteDownload(relativePath)
                dialog.dismiss()
            }
            .setNegativeButton("Cancel") { dialog, _ -> dialog.dismiss() }
            .show()
    }

    private fun showClearAllDownloadsDialog() {
        MaterialAlertDialogBuilder(this)
            .setTitle("Clear All Stored Readings?")
            .setMessage("Are you sure you want to delete ALL downloaded reading files from the Raspberry Pi? This action cannot be undone.")
            .setIcon(android.R.drawable.ic_dialog_alert)
            .setPositiveButton("Delete All") { dialog, _ ->
                viewModel.deleteAllDownloads()
                dialog.dismiss()
            }
            .setNegativeButton("Cancel") { dialog, _ -> dialog.dismiss() }
            .show()
    }

    private fun showCloudflareConfigDialog() {
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(50, 40, 50, 10)
        }

        val etEndpointUrl = EditText(this).apply {
            hint = "Endpoint URL (https://<ACCOUNT_ID>.r2.cloudflarestorage.com)"
            setText(viewModel.prefManager.getEndpointUrl())
        }
        val etAccessKeyId = EditText(this).apply {
            hint = "R2 Access Key ID"
            setText(viewModel.prefManager.getAccessKeyId())
        }
        val etSecretKey = EditText(this).apply {
            hint = "R2 Secret Access Key"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setText(viewModel.prefManager.getSecretAccessKey())
        }
        val etBucketName = EditText(this).apply {
            hint = "R2 Bucket Name"
            setText(viewModel.prefManager.getBucketName())
        }

        layout.addView(etEndpointUrl)
        layout.addView(etAccessKeyId)
        layout.addView(etSecretKey)
        layout.addView(etBucketName)

        MaterialAlertDialogBuilder(this)
            .setTitle("Cloudflare R2 Credentials")
            .setView(layout)
            .setPositiveButton("Save Credentials") { dialog, _ ->
                val endpointUrl = etEndpointUrl.text.toString().trim()
                val keyId = etAccessKeyId.text.toString().trim()
                val secKey = etSecretKey.text.toString().trim()
                val bucket = etBucketName.text.toString().trim()

                if (endpointUrl.isNotBlank() && keyId.isNotBlank() && secKey.isNotBlank() && bucket.isNotBlank()) {
                    viewModel.saveCloudflareConfig(endpointUrl, keyId, secKey, bucket)
                    Toast.makeText(this, "Credentials saved locally & sent to Pi!", Toast.LENGTH_SHORT).show()
                } else {
                    Toast.makeText(this, "All credential fields are required", Toast.LENGTH_SHORT).show()
                }
                dialog.dismiss()
            }
            .setNegativeButton("Cancel") { dialog, _ -> dialog.dismiss() }
            .show()
    }

    private fun showShutdownConfirmationDialog() {
        MaterialAlertDialogBuilder(this)
            .setTitle("Shutdown Raspberry Pi?")
            .setMessage("Are you sure you want to shut down the Raspberry Pi Hub?\n\nThis will power off the system and close the Bluetooth connection.")
            .setIcon(android.R.drawable.ic_dialog_alert)
            .setPositiveButton("Shut Down") { dialog, _ ->
                viewModel.shutdownHub()
                Toast.makeText(this, "Shutdown command sent to Raspberry Pi", Toast.LENGTH_SHORT).show()
                dialog.dismiss()
            }
            .setNegativeButton("Cancel") { dialog, _ ->
                dialog.dismiss()
            }
            .show()
    }

    private fun updateErrorUi(appError: String?, hubError: String?) {
        val activeError = hubError ?: appError
        if (!activeError.isNullOrBlank()) {
            binding.cardError.visibility = View.VISIBLE
            binding.tvErrorMessage.text = activeError
        } else {
            binding.cardError.visibility = View.GONE
        }
    }
}
