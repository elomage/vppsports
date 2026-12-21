package com.example.hubapp.viewmodel

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.example.hubapp.bluetooth.HubBluetoothController
import com.example.hubapp.model.BtDevice
import com.example.hubapp.model.ConnectionState
import com.example.hubapp.model.DownloadedFile
import com.example.hubapp.model.HubStatus
import com.example.hubapp.model.WifiNetwork
import com.example.hubapp.util.CloudflarePrefManager
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

class HubViewModel(application: Application) : AndroidViewModel(application) {

    val bluetoothController = HubBluetoothController(application.applicationContext)
    val prefManager = CloudflarePrefManager(application.applicationContext)

    val connectionState: StateFlow<ConnectionState> = bluetoothController.connectionState
    val hubStatus: StateFlow<HubStatus> = bluetoothController.hubStatus
    val errorMessage: StateFlow<String?> = bluetoothController.errorMessage

    val wifiNetworks: StateFlow<List<WifiNetwork>> = bluetoothController.wifiNetworks
    val wifiConnectResult: StateFlow<String?> = bluetoothController.wifiConnectResult
    val cloudflareResult: StateFlow<String?> = bluetoothController.cloudflareResult

    val downloadedFiles: StateFlow<List<DownloadedFile>> = bluetoothController.downloadedFiles
    val fileOperationResult: StateFlow<String?> = bluetoothController.fileOperationResult

    private val _pairedDevices = MutableStateFlow<List<BtDevice>>(emptyList())
    val pairedDevices: StateFlow<List<BtDevice>> = _pairedDevices.asStateFlow()

    private val _selectedDevice = MutableStateFlow<BtDevice?>(null)
    val selectedDevice: StateFlow<BtDevice?> = _selectedDevice.asStateFlow()

    fun loadPairedDevices() {
        viewModelScope.launch {
            _pairedDevices.value = bluetoothController.getPairedDevices()
        }
    }

    fun selectDevice(device: BtDevice) {
        _selectedDevice.value = device
    }

    fun connectToSelectedDevice() {
        val device = _selectedDevice.value ?: return
        bluetoothController.connect(device.address)
    }

    fun disconnect() {
        bluetoothController.disconnect()
    }

    fun listDownloads() {
        bluetoothController.listDownloads()
    }

    fun deleteDownload(relativePath: String) {
        bluetoothController.deleteDownload(relativePath)
    }

    fun deleteAllDownloads() {
        bluetoothController.deleteAllDownloads()
    }

    fun clearFileOperationResult() {
        bluetoothController.clearFileOperationResult()
    }

    fun scanWifi() {
        bluetoothController.scanWifi()
    }

    fun connectWifi(ssid: String, pass: String) {
        bluetoothController.connectWifi(ssid, pass)
    }

    fun clearWifiResult() {
        bluetoothController.clearWifiResult()
    }

    fun uploadToCloudflare() {
        bluetoothController.uploadToCloudflare()
    }

    fun saveCloudflareConfig(endpointUrl: String, accessKeyId: String, secretAccessKey: String, bucketName: String) {
        prefManager.saveConfig(endpointUrl, accessKeyId, secretAccessKey, bucketName)
        bluetoothController.saveCloudflareConfig(endpointUrl, accessKeyId, secretAccessKey, bucketName)
    }

    fun clearCloudflareResult() {
        bluetoothController.clearCloudflareResult()
    }

    fun startRecording() {
        bluetoothController.startRecording()
    }

    fun stopRecording() {
        bluetoothController.stopRecording()
    }

    fun sendData() {
        bluetoothController.sendData()
    }

    fun cancelTransfer() {
        bluetoothController.cancelTransfer()
    }

    fun refreshSlaves() {
        bluetoothController.refreshSlaves()
    }

    fun dismissError() {
        bluetoothController.clearError()
        bluetoothController.clearErrorMessage()
    }

    fun shutdownHub() {
        bluetoothController.shutdownHub()
    }

    override fun onCleared() {
        super.onCleared()
        bluetoothController.disconnect()
    }
}
