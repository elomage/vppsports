#!/usr/bin/env python3
"""
Cloudflare R2 / S3 File Uploader for Raspberry Pi Hub.
Recursively uploads all files and folders from /home/sensorhub2/masterNode3/downloads to Cloudflare.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any, Optional

CONFIG_PATH = Path("/home/sensorhub2/masterNode3/cloudflare_config.json")
DEFAULT_DOWNLOADS_DIR = Path("/home/sensorhub2/masterNode3/downloads")


class CloudflareUploader:
    """Helper class to upload local download folders to Cloudflare R2 Storage."""

    def __init__(self, config_file: Path = CONFIG_PATH) -> None:
        self.config_file = config_file
        self.config = self.load_config()

    def load_config(self) -> dict[str, str]:
        if self.config_file.exists():
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as exc:
                print(f"Error loading Cloudflare config: {exc}")
        return {
            "endpoint_url": "",
            "access_key_id": "",
            "secret_access_key": "",
            "bucket_name": "",
        }

    def save_config(
        self,
        endpoint_url: str,
        access_key_id: str,
        secret_access_key: str,
        bucket_name: str,
        account_id: str = "",
    ) -> None:
        clean_url = endpoint_url.strip()
        if clean_url and not clean_url.startswith(("http://", "https://")):
            clean_url = f"https://{clean_url}"

        self.config = {
            "endpoint_url": clean_url,
            "access_key_id": access_key_id.strip(),
            "secret_access_key": secret_access_key.strip(),
            "bucket_name": bucket_name.strip(),
            "account_id": account_id.strip(),
        }
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_file, "w", encoding="utf-8") as f:
            json.dump(self.config, f, indent=2)

    def is_configured(self) -> bool:
        endpoint = self.config.get("endpoint_url") or self.config.get("account_id")
        return bool(
            endpoint
            and self.config.get("access_key_id")
            and self.config.get("secret_access_key")
            and self.config.get("bucket_name")
        )

    def get_endpoint_url(self) -> str:
        url = self.config.get("endpoint_url", "").strip()
        if url:
            return url
        acc_id = self.config.get("account_id", "").strip()
        if acc_id:
            return f"https://{acc_id}.r2.cloudflarestorage.com"
        return ""

    def upload_downloads_directory(
        self, downloads_dir: Path = DEFAULT_DOWNLOADS_DIR
    ) -> tuple[bool, int, str]:
        """
        Recursively upload all files and subfolders in downloads_dir to Cloudflare R2.
        Returns (success: bool, files_uploaded_count: int, message: str)
        """
        if not downloads_dir.exists():
            return False, 0, f"Downloads directory '{downloads_dir}' does not exist."

        if not self.is_configured():
            return (
                False,
                0,
                f"Cloudflare credentials not configured in {self.config_file}. Add credentials first.",
            )

        endpoint_url = self.get_endpoint_url()
        access_key_id = self.config["access_key_id"]
        secret_access_key = self.config["secret_access_key"]
        bucket_name = self.config["bucket_name"]

        # Try boto3 S3 client first
        try:
            import boto3  # type: ignore
            from botocore.config import Config  # type: ignore

            s3 = boto3.client(
                "s3",
                endpoint_url=endpoint_url,
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                config=Config(signature_version="s3v4"),
                region_name="auto",
            )

            uploaded_count = 0
            for root, _, files in os.walk(downloads_dir):
                for file_name in files:
                    local_path = Path(root) / file_name
                    # Compute relative key e.g. "downloads/slave_0x13/brauciens_1.BIN"
                    try:
                        relative_path = local_path.relative_to(downloads_dir.parent)
                    except ValueError:
                        relative_path = local_path.relative_to(downloads_dir)
                    object_key = relative_path.as_posix()

                    print(
                        f"Uploading {local_path} -> Cloudflare R2 bucket '{bucket_name}', key '{object_key}'..."
                    )
                    s3.upload_file(str(local_path), bucket_name, object_key)
                    uploaded_count += 1

            if uploaded_count == 0:
                return True, 0, "No files found in downloads directory to upload."

            return (
                True,
                uploaded_count,
                f"Successfully uploaded {uploaded_count} file(s) to Cloudflare R2 bucket '{bucket_name}'.",
            )

        except ImportError:
            # Fallback to AWS CLI sync if installed
            if shutil.which("aws"):
                try:
                    env = os.environ.copy()
                    env["AWS_ACCESS_KEY_ID"] = access_key_id
                    env["AWS_SECRET_ACCESS_KEY"] = secret_access_key
                    cmd = [
                        "aws",
                        "s3",
                        "sync",
                        str(downloads_dir),
                        f"s3://{bucket_name}/downloads",
                        "--endpoint-url",
                        endpoint_url,
                    ]
                    res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120)
                    if res.returncode == 0:
                        return (
                            True,
                            1,
                            f"Sync to Cloudflare R2 bucket '{bucket_name}' completed via AWS CLI.",
                        )
                    else:
                        return False, 0, f"AWS CLI error: {res.stderr.strip()}"
                except Exception as exc:
                    return False, 0, f"AWS CLI sync failed: {exc}"

            return (
                False,
                0,
                "Missing dependency: boto3. Install it on Pi with: pip install boto3",
            )
        except Exception as exc:
            return False, 0, f"Cloudflare upload error: {exc}"
