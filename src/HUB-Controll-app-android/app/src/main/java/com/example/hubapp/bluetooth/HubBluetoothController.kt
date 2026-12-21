package com.example.hubapp.bluetooth

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothSocket
import android.content.Context
import com.example.hubapp.model.BtDevice
import com.example.hubapp.model.ConnectionState
import com.example.hubapp.model.DownloadedFile
import com.example.hubapp.model.HubActivity
import com.example.hubapp.model.HubStatus
import com.example.hubapp.model.WifiNetwork
import com.example.hubapp.model.WifiStatus
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStream
import java.util.UUID

/**
 * Helper class managing all Bluetooth connection, IO, Wi-Fi configuration,
 * Cloudflare R2 uploads, downloads list/deletion, and command handling for communicating with the Raspberry Pi Hub.
 */
class HubBluetoothController(private val context: Context) {

    companion object {
        private val SPP_UUID: UUID = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB")
    }

    private val bluetoothAdapter: BluetoothAdapter? by lazy {
        val manager = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
        manager?.adapter ?: BluetoothAdapter.getDefaultAdapter()
    }

    private var socket: BluetoothSocket? = null
    private var outputStream: OutputStream? = null

    private val _connectionState = MutableStateFlow(ConnectionState.DISCONNECTED)
    val connectionState: StateFlow<ConnectionState> = _connectionState.asStateFlow()

    private val _hubStatus = MutableStateFlow(HubStatus())
    val hubStatus: StateFlow<HubStatus> = _hubStatus.asStateFlow()

    private val _errorMessage = MutableStateFlow<String?>(null)
    val errorMessage: StateFlow<String?> = _errorMessage.asStateFlow()

    private val _wifiNetworks = MutableStateFlow<List<WifiNetwork>>(emptyList())
    val wifiNetworks: StateFlow<List<WifiNetwork>> = _wifiNetworks.asStateFlow()

    private val _wifiConnectResult = MutableStateFlow<String?>(null)
    val wifiConnectResult: StateFlow<String?> = _wifiConnectResult.asStateFlow()

    private val _cloudflareResult = MutableStateFlow<String?>(null)
    val cloudflareResult: StateFlow<String?> = _cloudflareResult.asStateFlow()

    private val _downloadedFiles = MutableStateFlow<List<DownloadedFile>>(emptyList())
    val downloadedFiles: StateFlow<List<DownloadedFile>> = _downloadedFiles.asStateFlow()

    private val _fileOperationResult = MutableStateFlow<String?>(null)
    val fileOperationResult: StateFlow<String?> = _fileOperationResult.asStateFlow()

    private val scope = CoroutineScope(Dispatchers.IO + Job())
    private var readerJob: Job? = null

    fun isBluetoothSupported(): Boolean = bluetoothAdapter != null

    fun isBluetoothEnabled(): Boolean = bluetoothAdapter?.isEnabled == true

    @SuppressLint("MissingPermission")
    fun getPairedDevices(): List<BtDevice> {
        val adapter = bluetoothAdapter ?: return emptyList()
        if (!adapter.isEnabled) return emptyList()

        return try {
            adapter.bondedDevices.map { device ->
                BtDevice(
                    name = device.name ?: "Unknown Device",
                    address = device.address
                )
            }
        } catch (e: Exception) {
            emptyList()
        }
    }

    @SuppressLint("MissingPermission")
    fun connect(deviceAddress: String) {
        if (_connectionState.value == ConnectionState.CONNECTING) return

        disconnect()
        _connectionState.value = ConnectionState.CONNECTING
        _errorMessage.value = null

        scope.launch {
            try {
                val adapter = bluetoothAdapter
                    ?: throw IllegalStateException("Bluetooth adapter not available")

                val device: BluetoothDevice = adapter.getRemoteDevice(deviceAddress)

                val connectedSocket: BluetoothSocket = try {
                    adapter.cancelDiscovery()
                    val s = device.createRfcommSocketToServiceRecord(SPP_UUID)
                    s.connect()
                    s
                } catch (e1: Exception) {
                    try {
                        adapter.cancelDiscovery()
                        val s = device.createInsecureRfcommSocketToServiceRecord(SPP_UUID)
                        s.connect()
                        s
                    } catch (e2: Exception) {
                        try {
                            adapter.cancelDiscovery()
                            val method = device.javaClass.getMethod("createRfcommSocket", Int::class.javaPrimitiveType)
                            val s = method.invoke(device, 1) as BluetoothSocket
                            s.connect()
                            s
                        } catch (e3: Exception) {
                            adapter.cancelDiscovery()
                            val method = device.javaClass.getMethod("createInsecureRfcommSocket", Int::class.javaPrimitiveType)
                            val s = method.invoke(device, 1) as BluetoothSocket
                            s.connect()
                            s
                        }
                    }
                }

                socket = connectedSocket
                outputStream = connectedSocket.outputStream
                _connectionState.value = ConnectionState.CONNECTED

                startListening(connectedSocket)
                sendCommand("GET_STATUS")
                listDownloads()
            } catch (e: Exception) {
                disconnect()
                _connectionState.value = ConnectionState.ERROR
                _errorMessage.value = "Failed to connect: ${e.localizedMessage ?: e.message}"
            }
        }
    }

    private fun startListening(socket: BluetoothSocket) {
        readerJob?.cancel()
        readerJob = scope.launch {
            try {
                val reader = BufferedReader(InputStreamReader(socket.inputStream, "UTF-8"))
                while (socket.isConnected) {
                    val line = reader.readLine() ?: break
                    if (line.isNotBlank()) {
                        parseIncomingMessage(line)
                    }
                }
            } catch (e: Exception) {
                if (_connectionState.value == ConnectionState.CONNECTED) {
                    _errorMessage.value = "Connection lost: ${e.localizedMessage}"
                }
            } finally {
                if (_connectionState.value == ConnectionState.CONNECTED) {
                    _connectionState.value = ConnectionState.DISCONNECTED
                }
            }
        }
    }

    private fun parseIncomingMessage(jsonStr: String) {
        try {
            val json = JSONObject(jsonStr)
            val type = json.optString("type", "")

            if (type == "status") {
                val activityStr = json.optString("activity", "STANDBY")
                val activity = when (activityStr) {
                    "STANDBY" -> HubActivity.STANDBY
                    "DATA_READ" -> HubActivity.DATA_READ
                    "DATA_TRANSFER" -> HubActivity.DATA_TRANSFER
                    "ERROR" -> HubActivity.ERROR
                    else -> HubActivity.UNKNOWN
                }

                val slavesArray = json.optJSONArray("slaves")
                val slaves = mutableListOf<String>()
                if (slavesArray != null) {
                    for (i in 0 until slavesArray.length()) {
                        slaves.add(slavesArray.getString(i))
                    }
                }

                val recordingActive = json.optBoolean("recording_active", false)
                val transferActive = json.optBoolean("transfer_active", false)
                val lastError = if (json.isNull("last_error")) null else json.optString("last_error")
                val timestamp = json.optDouble("timestamp", 0.0)

                val wifiObj = json.optJSONObject("wifi")
                val wifiStatus = if (wifiObj != null) {
                    WifiStatus(
                        isConnected = wifiObj.optBoolean("connected", false),
                        ssid = if (wifiObj.isNull("ssid")) null else wifiObj.optString("ssid"),
                        ipAddress = if (wifiObj.isNull("ip")) null else wifiObj.optString("ip")
                    )
                } else {
                    _hubStatus.value.wifiStatus
                }

                _hubStatus.value = HubStatus(
                    activity = activity,
                    slaves = slaves,
                    isRecordingActive = recordingActive,
                    isTransferActive = transferActive,
                    lastError = lastError,
                    wifiStatus = wifiStatus,
                    timestamp = timestamp
                )
            } else if (type == "downloads_list") {
                val filesArray = json.optJSONArray("files")
                val list = mutableListOf<DownloadedFile>()
                if (filesArray != null) {
                    for (i in 0 until filesArray.length()) {
                        val item = filesArray.getJSONObject(i)
                        list.add(
                            DownloadedFile(
                                relativePath = item.optString("relative_path", ""),
                                filename = item.optString("filename", ""),
                                sizeBytes = item.optLong("size_bytes", 0L),
                                formattedSize = item.optString("formatted_size", "0 B"),
                                modifiedTime = item.optDouble("modified_time", 0.0)
                            )
                        )
                    }
                }
                _downloadedFiles.value = list
            } else if (type == "delete_result") {
                val msg = json.optString("message", "Operation complete")
                _fileOperationResult.value = msg

                val filesArray = json.optJSONArray("files")
                val list = mutableListOf<DownloadedFile>()
                if (filesArray != null) {
                    for (i in 0 until filesArray.length()) {
                        val item = filesArray.getJSONObject(i)
                        list.add(
                            DownloadedFile(
                                relativePath = item.optString("relative_path", ""),
                                filename = item.optString("filename", ""),
                                sizeBytes = item.optLong("size_bytes", 0L),
                                formattedSize = item.optString("formatted_size", "0 B"),
                                modifiedTime = item.optDouble("modified_time", 0.0)
                            )
                        )
                    }
                }
                _downloadedFiles.value = list
            } else if (type == "wifi_networks") {
                val netArray = json.optJSONArray("networks")
                val list = mutableListOf<WifiNetwork>()
                if (netArray != null) {
                    for (i in 0 until netArray.length()) {
                        val item = netArray.getJSONObject(i)
                        list.add(
                            WifiNetwork(
                                ssid = item.optString("ssid", ""),
                                signal = item.optInt("signal", 0),
                                security = item.optString("security", "Open")
                            )
                        )
                    }
                }
                _wifiNetworks.value = list
            } else if (type == "wifi_connect_result") {
                val success = json.optBoolean("success", false)
                val msg = json.optString("message", "Result")
                val ip = if (json.isNull("ip")) null else json.optString("ip")
                _wifiConnectResult.value = if (success) {
                    "Connected to Wi-Fi! IP: ${ip ?: "Active"}"
                } else {
                    "Wi-Fi Failed: $msg"
                }
            } else if (type == "cloudflare_result") {
                val success = json.optBoolean("success", false)
                val msg = json.optString("message", "")
                _cloudflareResult.value = if (success) {
                    "Cloudflare Upload: $msg"
                } else {
                    "Cloudflare Error: $msg"
                }
            } else if (type == "cloudflare_config_result") {
                val msg = json.optString("message", "Config Saved")
                _cloudflareResult.value = msg
            } else if (type == "error") {
                val errMsg = json.optString("message", "Unknown error")
                _errorMessage.value = errMsg
            }
        } catch (e: Exception) {
            // Ignore malformed lines
        }
    }

    fun sendCommand(command: String) {
        if (_connectionState.value != ConnectionState.CONNECTED) {
            _errorMessage.value = "Not connected to Raspberry Pi"
            return
        }

        scope.launch {
            try {
                val out = outputStream
                    ?: throw IllegalStateException("Output stream is null")
                val jsonCmd = JSONObject().apply {
                    put("command", command)
                }
                val data = jsonCmd.toString() + "\n"
                out.write(data.toByteArray(Charsets.UTF_8))
                out.flush()
            } catch (e: Exception) {
                _errorMessage.value = "Failed to send command: ${e.localizedMessage}"
            }
        }
    }

    fun listDownloads() = sendCommand("LIST_DOWNLOADS")

    fun deleteDownload(relativePath: String) {
        if (_connectionState.value != ConnectionState.CONNECTED) return
        scope.launch {
            try {
                val out = outputStream ?: return@launch
                val jsonCmd = JSONObject().apply {
                    put("command", "DELETE_DOWNLOAD")
                    put("relative_path", relativePath)
                }
                out.write((jsonCmd.toString() + "\n").toByteArray(Charsets.UTF_8))
                out.flush()
            } catch (e: Exception) {
                _errorMessage.value = "Failed to send delete command: ${e.localizedMessage}"
            }
        }
    }

    fun deleteAllDownloads() = sendCommand("DELETE_ALL_DOWNLOADS")

    fun clearFileOperationResult() {
        _fileOperationResult.value = null
    }

    fun scanWifi() = sendCommand("SCAN_WIFI")

    fun connectWifi(ssid: String, pass: String) {
        if (_connectionState.value != ConnectionState.CONNECTED) return
        scope.launch {
            try {
                val out = outputStream ?: return@launch
                val jsonCmd = JSONObject().apply {
                    put("command", "CONNECT_WIFI")
                    put("ssid", ssid)
                    put("password", pass)
                }
                out.write((jsonCmd.toString() + "\n").toByteArray(Charsets.UTF_8))
                out.flush()
            } catch (e: Exception) {
                _errorMessage.value = "Failed to send Wi-Fi command: ${e.localizedMessage}"
            }
        }
    }

    fun clearWifiResult() {
        _wifiConnectResult.value = null
    }

    fun uploadToCloudflare() = sendCommand("UPLOAD_CLOUDFLARE")

    fun saveCloudflareConfig(endpointUrl: String, accessKeyId: String, secretAccessKey: String, bucketName: String) {
        if (_connectionState.value != ConnectionState.CONNECTED) return
        scope.launch {
            try {
                val out = outputStream ?: return@launch
                val jsonCmd = JSONObject().apply {
                    put("command", "SAVE_CLOUDFLARE_CONFIG")
                    put("endpoint_url", endpointUrl)
                    put("access_key_id", accessKeyId)
                    put("secret_access_key", secretAccessKey)
                    put("bucket_name", bucketName)
                }
                out.write((jsonCmd.toString() + "\n").toByteArray(Charsets.UTF_8))
                out.flush()
            } catch (e: Exception) {
                _errorMessage.value = "Failed to send Cloudflare config: ${e.localizedMessage}"
            }
        }
    }

    fun clearCloudflareResult() {
        _cloudflareResult.value = null
    }

    fun startRecording() = sendCommand("START")
    fun stopRecording() = sendCommand("STOP")
    fun sendData() = sendCommand("SEND_DATA")
    fun cancelTransfer() = sendCommand("CANCEL_TRANSFER")
    fun refreshSlaves() = sendCommand("REFRESH")
    fun clearError() = sendCommand("CLEAR_ERROR")
    fun shutdownHub() = sendCommand("SHUTDOWN")

    fun disconnect() {
        readerJob?.cancel()
        readerJob = null

        try {
            outputStream?.close()
        } catch (_: Exception) {}
        outputStream = null

        try {
            socket?.close()
        } catch (_: Exception) {}
        socket = null

        _connectionState.value = ConnectionState.DISCONNECTED
    }

    fun clearErrorMessage() {
        _errorMessage.value = null
    }
}
