package com.v2ray.ang.booster

import android.content.Context
import com.tencent.mmkv.MMKV

/** 登录态与会员信息缓存（只放本地，服务端才是准）。 */
object BoosterStore {
    private const val ID = "booster_auth"

    private fun kv(context: Context): MMKV = MMKV.mmkvWithID(ID, MMKV.MULTI_PROCESS_MODE)

    fun token(context: Context): String? =
        kv(context).decodeString("token", null)?.takeIf { it.isNotBlank() }

    fun saveSession(context: Context, token: String, user: BoosterUser) {
        kv(context).encode("token", token)
        saveUser(context, user)
    }

    fun saveUser(context: Context, user: BoosterUser) {
        kv(context).encode("username", user.username)
        kv(context).encode("expireAt", user.expireAt)
        kv(context).encode("active", user.active)
        kv(context).encode("daysLeft", user.daysLeft)
    }

    fun cachedUser(context: Context): BoosterUser? {
        val name = kv(context).decodeString("username", null) ?: return null
        return BoosterUser(
            username = name,
            expireAt = kv(context).decodeLong("expireAt", 0L),
            active = kv(context).decodeBool("active", false),
            daysLeft = kv(context).decodeInt("daysLeft", 0),
        )
    }

    fun logout(context: Context) {
        kv(context).clearAll()
    }

    fun importedSignature(context: Context): String = kv(context).decodeString("imported", "") ?: ""

    fun markImported(context: Context, signature: String) {
        kv(context).encode("imported", signature)
    }

    internal fun kvPublic(context: Context): MMKV = kv(context)
}
