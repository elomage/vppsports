package com.example.hubapp.util

import android.content.Context
import android.content.SharedPreferences

class CloudflarePrefManager(context: Context) {

    private val prefs: SharedPreferences =
        context.getSharedPreferences("cloudflare_prefs", Context.MODE_PRIVATE)

    fun saveConfig(
        endpointUrl: String,
        accessKeyId: String,
        secretAccessKey: String,
        bucketName: String
    ) {
        prefs.edit()
            .putString("endpoint_url", endpointUrl)
            .putString("access_key_id", accessKeyId)
            .putString("secret_access_key", secretAccessKey)
            .putString("bucket_name", bucketName)
            .apply()
    }

    fun getEndpointUrl(): String = prefs.getString("endpoint_url", "") ?: ""
    fun getAccessKeyId(): String = prefs.getString("access_key_id", "") ?: ""
    fun getSecretAccessKey(): String = prefs.getString("secret_access_key", "") ?: ""
    fun getBucketName(): String = prefs.getString("bucket_name", "") ?: ""
}
