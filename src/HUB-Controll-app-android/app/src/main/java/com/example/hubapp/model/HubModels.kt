package com.example.hubapp.model

enum class ConnectionState {
    DISCONNECTED,
    CONNECTING,
    CONNECTED,
    ERROR
}

enum class HubActivity {
    STANDBY,
    DATA_READ,      // Recording
    DATA_TRANSFER,  // File transfer from Pico slaves
    ERROR,
    UNKNOWN
}

data class WifiStatus(
    val isConnected: Boolean = false,
    val ssid: String? = null,
    val ipAddress: String? = null
)

data class WifiNetwork(
    val ssid: String,
    val signal: Int = 0,
    val security: String = "Open"
)

data class DownloadedFile(
    val relativePath: String,
    val filename: String,
    val sizeBytes: Long = 0L,
    val formattedSize: String = "0 B",
    val modifiedTime: Double = 0.0
)

data class HubStatus(
    val activity: HubActivity = HubActivity.STANDBY,
    val slaves: List<String> = emptyList(),
    val isRecordingActive: Boolean = false,
    val isTransferActive: Boolean = false,
    val lastError: String? = null,
    val wifiStatus: WifiStatus = WifiStatus(),
    val timestamp: Double = 0.0
)

data class BtDevice(
    val name: String,
    val address: String
)
