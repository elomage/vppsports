#!/usr/bin/env python3
"""
Bluetooth RFCOMM SPP helper for Raspberry Pi 3 Hub Controller.
Includes Wi-Fi scanning, connection control, Cloudflare R2 uploading,
and downloaded files browsing & deletion.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
from typing import TYPE_CHECKING, Any, Optional

try:
    try:
        from HUB.cloudflare_lib import CloudflareUploader
    except ImportError:
        from cloudflare_lib import CloudflareUploader  # type: ignore
except Exception:
    CloudflareUploader = None  # type: ignore

if TYPE_CHECKING:
    from HUB.hub import HubButtonController

SPP_UUID = "00001101-0000-1000-8000-00805F9B34FB"

CMD_START = 0x01
CMD_STOP = 0x02
CMD_SEND_DATA = 0x03
DEFAULT_OUTPUT_DIR = Path("/home/sensorhub2/masterNode3/downloads")
DEFAULT_DOWNLOADS_DIR = DEFAULT_OUTPUT_DIR


def list_downloads_files(downloads_dir: Path = DEFAULT_DOWNLOADS_DIR) -> list[dict[str, Any]]:
    file_list: list[dict[str, Any]] = []
    if not downloads_dir.exists():
        return file_list

    for root, _, files in os.walk(downloads_dir):
        for file_name in files:
            full_path = Path(root) / file_name
            try:
                rel_path = full_path.relative_to(downloads_dir).as_posix()
                size_bytes = full_path.stat().st_size
                mtime = full_path.stat().st_mtime

                if size_bytes < 1024:
                    fmt_size = f"{size_bytes} B"
                elif size_bytes < 1024 * 1024:
                    fmt_size = f"{size_bytes / 1024:.1f} KB"
                else:
                    fmt_size = f"{size_bytes / (1024 * 1024):.1f} MB"

                file_list.append(
                    {
                        "relative_path": rel_path,
                        "filename": file_name,
                        "size_bytes": size_bytes,
                        "formatted_size": fmt_size,
                        "modified_time": mtime,
                    }
                )
            except Exception:
                pass
    return file_list


def delete_download_file(relative_path: str, downloads_dir: Path = DEFAULT_DOWNLOADS_DIR) -> tuple[bool, str]:
    if not relative_path or relative_path.strip() in (".", "/", "\\"):
        return False, "Invalid path"

    try:
        downloads_dir_resolved = downloads_dir.resolve()
        target_path = (downloads_dir / relative_path).resolve()
        target_path.relative_to(downloads_dir_resolved)
    except Exception:
        return False, "Access denied: Path is outside downloads directory"

    if not target_path.exists():
        return False, f"File or folder '{relative_path}' not found"

    try:
        if target_path.is_dir():
            shutil.rmtree(target_path)
            return True, f"Folder '{relative_path}' deleted successfully"
        else:
            target_path.unlink()
            return True, f"File '{relative_path}' deleted successfully"
    except Exception as exc:
        return False, f"Failed to delete '{relative_path}': {exc}"


def delete_all_downloads(downloads_dir: Path = DEFAULT_DOWNLOADS_DIR) -> tuple[bool, str]:
    if not downloads_dir.exists():
        return True, "Downloads folder is empty"

    try:
        for item in downloads_dir.iterdir():
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
        return True, "All downloads deleted successfully"
    except Exception as exc:
        return False, f"Failed to clear downloads: {exc}"


def scan_wifi_networks() -> list[dict[str, Any]]:
    """Scan available Wi-Fi SSIDs using nmcli or iwlist fallback."""
    networks: list[dict[str, Any]] = []

    if shutil.which("nmcli"):
        try:
            res = subprocess.run(
                ["sudo", "nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "yes"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            for line in res.stdout.splitlines():
                parts = line.split(":")
                if len(parts) >= 3 and parts[0].strip():
                    ssid = parts[0].strip()
                    try:
                        signal = int(parts[1].strip())
                    except ValueError:
                        signal = 0
                    sec = parts[2].strip() or "Open"
                    if not any(n["ssid"] == ssid for n in networks):
                        networks.append({"ssid": ssid, "signal": signal, "security": sec})
            return networks
        except Exception:
            pass

    # Fallback to iwlist wlan0 scan
    try:
        res = subprocess.run(
            ["iwlist", "wlan0", "scan"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        for line in res.stdout.splitlines():
            line_str = line.strip()
            if "ESSID:" in line_str:
                ssid = line_str.split("ESSID:")[1].strip('"')
                if ssid and not any(n["ssid"] == ssid for n in networks):
                    networks.append({"ssid": ssid, "signal": 70, "security": "WPA2"})
    except Exception:
        pass

    return networks


def get_current_wifi_status() -> dict[str, Any]:
    """Get connected SSID and IP address."""
    connected = False
    ssid: Optional[str] = None
    ip: Optional[str] = None

    if shutil.which("nmcli"):
        try:
            res = subprocess.run(
                ["sudo", "nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "dev"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            for line in res.stdout.splitlines():
                if "wifi:connected:" in line or "802-11-wireless:connected:" in line:
                    connected = True
                    parts = line.split(":")
                    if len(parts) >= 3 and parts[2].strip():
                        ssid = parts[2].strip()
        except Exception:
            pass

    # Get IP address
    try:
        res = subprocess.run(
            ["hostname", "-I"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        ips = res.stdout.strip().split()
        if ips:
            ip = ips[0]
            if not connected and not ips[0].startswith("127."):
                connected = True
    except Exception:
        pass

    return {"connected": connected, "ssid": ssid, "ip": ip}


def connect_to_wifi(ssid: str, password: str) -> tuple[bool, str, Optional[str]]:
    """Attempt connecting to Wi-Fi SSID with saved profile or new password using sudo nmcli."""
    if not ssid:
        return False, "SSID cannot be empty", None

    if shutil.which("nmcli"):
        try:
            clean_pass = password.strip() if password else ""

            if clean_pass:
                subprocess.run(["sudo", "nmcli", "connection", "delete", ssid], capture_output=True, timeout=5)
                res = subprocess.run(
                    ["sudo", "nmcli", "dev", "wifi", "connect", ssid, "password", clean_pass],
                    capture_output=True,
                    text=True,
                    timeout=25,
                )
                if res.returncode == 0:
                    time.sleep(2)
                    st = get_current_wifi_status()
                    return True, f"Connected to {ssid}", st.get("ip")
                else:
                    err_msg = res.stderr.strip() or res.stdout.strip() or "Wi-Fi connection failed"
                    return False, err_msg, None

            res_up = subprocess.run(
                ["sudo", "nmcli", "connection", "up", "id", ssid],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if res_up.returncode == 0:
                time.sleep(1)
                st = get_current_wifi_status()
                return True, f"Connected to saved network {ssid}", st.get("ip")

            res = subprocess.run(
                ["sudo", "nmcli", "dev", "wifi", "connect", ssid],
                capture_output=True,
                text=True,
                timeout=25,
            )
            if res.returncode == 0:
                time.sleep(2)
                st = get_current_wifi_status()
                return True, f"Connected to open network {ssid}", st.get("ip")

            err_msg = res.stderr.strip() or res.stdout.strip() or "Password required for this Wi-Fi network"
            return False, err_msg, None
        except Exception as exc:
            return False, str(exc), None

    return False, "nmcli is not installed on Raspberry Pi", None


class HubBluetoothManager:
    """
    Helper class that manages Bluetooth connection, command receiving,
    Wi-Fi controls, Cloudflare uploads, and status broadcasting for the Raspberry Pi Hub.
    """

    def __init__(
        self,
        controller: HubButtonController,
        port: int = 1,
        broadcast_interval: float = 1.5,
    ) -> None:
        self.controller = controller
        self.port = port
        self.broadcast_interval = broadcast_interval
        self.server_sock: Optional[socket.socket] = None
        self.client_sock: Optional[socket.socket] = None
        self.running = False
        self.lock = threading.Lock()
        self.accept_thread: Optional[threading.Thread] = None
        self.broadcast_thread: Optional[threading.Thread] = None
        self.wifi_cache_thread: Optional[threading.Thread] = None
        self.last_error: Optional[str] = None
        self.stop_requested = False
        self.output_dir = getattr(controller, "output_dir", DEFAULT_DOWNLOADS_DIR)
        self.cached_wifi_status: dict[str, Any] = {"connected": False, "ssid": None, "ip": None}

        if CloudflareUploader is not None:
            try:
                self.cf_uploader = CloudflareUploader()
            except Exception:
                self.cf_uploader = None
        else:
            self.cf_uploader = None

    def start(self) -> None:
        """Start the Bluetooth RFCOMM server, status broadcaster, and Wi-Fi cache updater."""
        if self.running:
            return
        self.running = True

        # Register SPP service via sdptool on Raspberry Pi OS
        try:
            subprocess.run(
                ["sdptool", "add", "SPP"],
                capture_output=True,
                timeout=2,
            )
        except Exception:
            pass

        self.accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.accept_thread.start()

        self.broadcast_thread = threading.Thread(target=self._broadcast_loop, daemon=True)
        self.broadcast_thread.start()

        self.wifi_cache_thread = threading.Thread(target=self._update_wifi_cache_loop, daemon=True)
        self.wifi_cache_thread.start()

        print(f"Bluetooth RFCOMM server started on channel {self.port}")

    def _update_wifi_cache_loop(self) -> None:
        """Update Wi-Fi status cache asynchronously without blocking Bluetooth IO."""
        while self.running:
            try:
                st = get_current_wifi_status()
                with self.lock:
                    self.cached_wifi_status = st
            except Exception:
                pass
            time.sleep(5.0)

    def _accept_loop(self) -> None:
        while self.running:
            try:
                sock = None
                try:
                    import bluetooth  # type: ignore

                    bt_sock = bluetooth.BluetoothSocket(bluetooth.RFCOMM)
                    bt_sock.bind(("", self.port))
                    bt_sock.listen(1)
                    try:
                        bluetooth.advertise_service(
                            bt_sock,
                            "HubServer",
                            service_id=SPP_UUID,
                            service_classes=[SPP_UUID, bluetooth.SERIAL_PORT_CLASS],
                            profiles=[bluetooth.SERIAL_PORT_PROFILE],
                        )
                    except Exception:
                        pass
                    sock = bt_sock
                except ImportError:
                    bdaddr_any = getattr(socket, "BDADDR_ANY", "00:00:00:00:00:00")
                    native_sock = socket.socket(
                        socket.AF_BLUETOOTH,
                        socket.SOCK_STREAM,
                        socket.BTPROTO_RFCOMM,
                    )
                    native_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    native_sock.bind((bdaddr_any, self.port))
                    native_sock.listen(1)
                    sock = native_sock

                self.server_sock = sock
                print(f"Bluetooth server listening on RFCOMM channel {self.port}...")
                client, client_info = sock.accept()
                print(f"Bluetooth client connected: {client_info}")

                with self.lock:
                    self.client_sock = client

                self.broadcast_status()
                self._handle_client(client)
            except Exception as exc:
                if self.running:
                    print(f"Bluetooth socket/connection error: {exc}")
                    time.sleep(2)
            finally:
                self._close_client()
                if self.server_sock:
                    try:
                        self.server_sock.close()
                    except Exception:
                        pass
                    self.server_sock = None

    def _handle_client(self, client: socket.socket) -> None:
        buffer = ""
        client.settimeout(1.0)
        while self.running:
            try:
                data = client.recv(1024)
                if not data:
                    print("Bluetooth client disconnected.")
                    break
                buffer += data.decode("utf-8", errors="ignore")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    line = line.strip()
                    if line:
                        self._process_command(line)
            except socket.timeout:
                continue
            except Exception as exc:
                print(f"Bluetooth client read error: {exc}")
                break

    def _process_command(self, line: str) -> None:
        try:
            data = json.loads(line)
            command_str = str(data.get("command", "")).upper()
            print(f"Received BT command: {command_str}")

            threading.Thread(
                target=self._execute_command,
                args=(command_str, data),
                daemon=True,
            ).start()
        except Exception as exc:
            print(f"Failed to parse BT command '{line}': {exc}")

    def _execute_command(self, cmd_str: str, payload_data: dict[str, Any]) -> None:
        out_dir = self.output_dir or getattr(self.controller, "output_dir", DEFAULT_DOWNLOADS_DIR)
        try:
            if cmd_str in ("STOP", "CANCEL_TRANSFER"):
                if self.controller.transfer_active:
                    print("Cancel transfer requested via Bluetooth.")
                    self.stop_requested = True
                else:
                    self.controller.handle_button(CMD_STOP, out_dir)
            elif cmd_str == "START":
                self.controller.handle_button(CMD_START, out_dir)
            elif cmd_str == "SEND_DATA":
                self.stop_requested = False
                self.controller.handle_button(
                    CMD_SEND_DATA,
                    out_dir,
                    should_stop=lambda: self.stop_requested,
                )
            elif cmd_str == "REFRESH":
                self.controller.refresh_slaves()
            elif cmd_str == "LIST_DOWNLOADS":
                files = list_downloads_files(out_dir)
                self._send_payload({"type": "downloads_list", "files": files})
            elif cmd_str == "DELETE_DOWNLOAD":
                rel_p = str(payload_data.get("relative_path", "")).strip()
                ok, msg = delete_download_file(rel_p, out_dir)
                files = list_downloads_files(out_dir)
                self._send_payload({"type": "delete_result", "success": ok, "message": msg, "files": files})
            elif cmd_str == "DELETE_ALL_DOWNLOADS":
                ok, msg = delete_all_downloads(out_dir)
                files = list_downloads_files(out_dir)
                self._send_payload({"type": "delete_result", "success": ok, "message": msg, "files": files})
            elif cmd_str == "SCAN_WIFI":
                print("Scanning Wi-Fi networks...")
                networks = scan_wifi_networks()
                self._send_payload({"type": "wifi_networks", "networks": networks})
            elif cmd_str == "CONNECT_WIFI":
                ssid = str(payload_data.get("ssid", "")).strip()
                password = str(payload_data.get("password", ""))
                print(f"Attempting Wi-Fi connection to SSID: {ssid}")
                ok, msg, ip = connect_to_wifi(ssid, password)
                self.cached_wifi_status = get_current_wifi_status()
                self._send_payload(
                    {"type": "wifi_connect_result", "success": ok, "message": msg, "ip": ip, "ssid": ssid}
                )
            elif cmd_str == "GET_WIFI_STATUS":
                st = get_current_wifi_status()
                self.cached_wifi_status = st
                self._send_payload({"type": "wifi_status", "wifi": st})
            elif cmd_str == "UPLOAD_CLOUDFLARE":
                if self.cf_uploader is not None:
                    print(f"Initiating Cloudflare R2 upload for downloads folder: {out_dir}")
                    ok, count, msg = self.cf_uploader.upload_downloads_directory(out_dir)
                    self._send_payload(
                        {"type": "cloudflare_result", "success": ok, "count": count, "message": msg}
                    )
                else:
                    self._send_payload(
                        {"type": "cloudflare_result", "success": False, "count": 0, "message": "CloudflareUploader not initialized."}
                    )
            elif cmd_str == "SAVE_CLOUDFLARE_CONFIG":
                if self.cf_uploader is not None:
                    endpoint_url = str(payload_data.get("endpoint_url", ""))
                    key_id = str(payload_data.get("access_key_id", ""))
                    sec_key = str(payload_data.get("secret_access_key", ""))
                    bucket = str(payload_data.get("bucket_name", ""))
                    acc_id = str(payload_data.get("account_id", ""))
                    self.cf_uploader.save_config(
                        endpoint_url=endpoint_url,
                        access_key_id=key_id,
                        secret_access_key=sec_key,
                        bucket_name=bucket,
                        account_id=acc_id,
                    )
                    self._send_payload(
                        {
                            "type": "cloudflare_config_result",
                            "success": True,
                            "message": "Cloudflare R2 configuration saved.",
                        }
                    )
                else:
                    self._send_payload(
                        {
                            "type": "cloudflare_config_result",
                            "success": False,
                            "message": "Cloudflare module unavailable.",
                        }
                    )
            elif cmd_str == "CLEAR_ERROR":
                self.last_error = None
            elif cmd_str == "GET_STATUS":
                pass
            elif cmd_str == "SHUTDOWN":
                print("Shutdown command received via Bluetooth. Initiating system shutdown...")
                self.last_error = None
                self.broadcast_status()
                time.sleep(0.5)
                try:
                    self.controller.ready_led.off()
                    self.controller.recording_led.off()
                    self.controller.transfer_led.off()
                except Exception:
                    pass
                self.stop()
                try:
                    subprocess.run(["sudo", "shutdown", "-h", "now"], check=True)
                except Exception as exc:
                    print(f"Shutdown execution error: {exc}")
            else:
                print(f"Unknown command: {cmd_str}")
        except Exception as exc:
            self.report_error(str(exc))
        finally:
            self.broadcast_status()

    def _send_payload(self, payload: dict[str, Any]) -> None:
        with self.lock:
            if not self.client_sock:
                return
            try:
                json_str = json.dumps(payload) + "\n"
                self.client_sock.sendall(json_str.encode("utf-8"))
            except Exception as exc:
                print(f"Error sending payload over BT: {exc}")

    def report_error(self, err: str) -> None:
        self.last_error = str(err)
        self.broadcast_status()

    def clear_error(self) -> None:
        self.last_error = None
        self.broadcast_status()

    def broadcast_status(self) -> None:
        with self.lock:
            if not self.client_sock:
                return

            if self.controller.transfer_active:
                activity = "DATA_TRANSFER"
            elif self.controller.recording_active:
                activity = "DATA_READ"
            elif self.last_error:
                activity = "ERROR"
            else:
                activity = "STANDBY"

            slave_addrs = getattr(self.controller.hub, "slave_addresses", [])
            slaves_formatted = [f"0x{addr:02X}" for addr in slave_addrs]
            is_cf_configured = self.cf_uploader.is_configured() if self.cf_uploader else False

            status_payload = {
                "type": "status",
                "activity": activity,
                "slaves": slaves_formatted,
                "recording_active": self.controller.recording_active,
                "transfer_active": self.controller.transfer_active,
                "last_error": self.last_error,
                "wifi": self.cached_wifi_status,
                "cloudflare_configured": is_cf_configured,
                "timestamp": time.time(),
            }

            try:
                json_str = json.dumps(status_payload) + "\n"
                self.client_sock.sendall(json_str.encode("utf-8"))
            except Exception as exc:
                print(f"Error broadcasting status over BT: {exc}")

    def _broadcast_loop(self) -> None:
        while self.running:
            time.sleep(self.broadcast_interval)
            self.broadcast_status()

    def _close_client(self) -> None:
        with self.lock:
            if self.client_sock:
                try:
                    self.client_sock.close()
                except Exception:
                    pass
                self.client_sock = None

    def stop(self) -> None:
        self.running = False
        self._close_client()
        if self.server_sock:
            try:
                self.server_sock.close()
            except Exception:
                pass
            self.server_sock = None
        print("Bluetooth server stopped.")
