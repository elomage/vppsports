# HubApp (Android Control Application)

`HubApp` is a native Kotlin Android application designed to remotely control and monitor a Raspberry Pi 3 I2C Master Hub over Bluetooth Classic (RFCOMM SPP). It provides live status telemetry, remote recording/transfer triggers, Wi-Fi network provisioning, Cloudflare R2 backup management, and file browsing/deletion.

---

## 📱 App Capabilities & Features

### 1. Bluetooth Connection Management
* **Device Selection**: Discovers and lists all paired Bluetooth devices on your phone.
* **Resilient Connection**: Connects to the Raspberry Pi over SPP (`00001101-0000-1000-8000-00805F9B34FB`) with multi-stage fallback (Secure SPP ➔ Insecure SPP ➔ Channel 1 RFCOMM).
* **Live Status Badge**: Visual connection indicator (*Disconnected*, *Connecting…*, *Connected*, *Connection Error*).

### 2. Hub Activity Telemetry & Controls
* **Live Status Card**: Real-time activity badge & description (`STANDBY`, `DATA READ / RECORDING`, `DATA TRANSFER`, `ERROR`).
* **Connected Sensor Nodes**: Displays the count and addresses of active Pico sensor nodes (e.g., `Node 0x13`).
* **Control Buttons**:
  * **START Recording**: Triggers sensor data sampling across all connected nodes.
  * **STOP Recording**: Stops active data sampling.
  * **SEND DATA (Transfer)**: Fetches binary log files (`.BIN`) from nodes to Pi storage.
  * **CANCEL DATA TRANSFER**: Aborts file transfer in progress.
  * **Rescan Nodes**: Forces an immediate I2C bus scan on the Pi.

### 3. Raspberry Pi Wi-Fi Provisioning
* **Wi-Fi Scanner**: Scans nearby SSIDs over Bluetooth without needing an HDMI monitor or keyboard.
* **Wi-Fi Connection**: Sends SSID and WPA password to connect the Pi to Wi-Fi.
* **Wi-Fi Status**: Displays active Wi-Fi connection name and assigned local IP address.

### 4. Cloudflare R2 Cloud Backup
* **One-Tap Backup**: Uploads all recorded binary files from the Pi's `/downloads` folder to Cloudflare R2 object storage.
* **Persistent Credentials**: Enter your Endpoint URL, Access Key, Secret Key, and Bucket Name once — credentials are saved locally in private `SharedPreferences` and synced to the Pi.

### 5. Stored Readings Management
* **File Browser**: Lists all downloaded sensor files, subfolders, and formatted file sizes (e.g. `12.4 KB`, `2.1 MB`).
* **Single File Delete**: Individual delete button next to each stored file with a confirmation dialog.
* **Clear All**: One-tap button to clear all stored readings from the Pi.

### 6. Safe System Shutdown
* **Remote Power Off**: Shutdown button with a confirmation dialog to safely turn off the Raspberry Pi.

---

## 🛠️ App Architecture & Stack

* **Language**: Kotlin 2.x
* **Minimum SDK**: API 24 (Android 7.0) | **Target SDK**: API 37 (Android 15)
* **Architecture Pattern**: MVVM (Model-View-ViewModel) + Repository Pattern
* **Concurrency & Flow**: Kotlin Coroutines & `StateFlow`
* **UI Toolkit**: Material Design 3 & ViewBinding (`ActivityMainBinding`)
* **Local Storage**: `SharedPreferences` (`CloudflarePrefManager`)

### Core Source Components

```text
app/src/main/java/com/example/hubapp/
├── MainActivity.kt                      # Main UI Controller & Material Dialogs
├── viewmodel/
│   └── HubViewModel.kt                  # UI State Holder & Coroutine Dispatcher
├── bluetooth/
│   └── HubBluetoothController.kt        # Bluetooth Socket IO & JSON Protocol Parser
├── model/
│   └── HubModels.kt                     # Data Models (HubStatus, WifiNetwork, DownloadedFile, etc.)
└── util/
    └── CloudflarePrefManager.kt         # Local SharedPreferences Manager for Cloudflare Credentials
```

---

## 🔒 Permissions Required

* `BLUETOOTH_CONNECT` & `BLUETOOTH_SCAN` (Android 12+)
* `BLUETOOTH` & `BLUETOOTH_ADMIN` (Android 11 and lower)
* `ACCESS_FINE_LOCATION` (Android 11 and lower)

---

## 🚀 Building & Installing

### Method A: Via Android Studio (Recommended)
1. Connect your phone via USB with **USB Debugging** enabled.
2. Select your device in the top toolbar dropdown.
3. Click the green **Run** ▶️ button (or press `Shift + F10`).

### Method B: Via Command Line (Gradle)
```powershell
# Build Debug APK
.\gradlew.bat app:assembleDebug
```

The compiled APK will be located at:
`app/build/outputs/apk/debug/app-debug.apk`
