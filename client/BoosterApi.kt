package com.v2ray.ang.booster

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.util.concurrent.TimeUnit

data class BoosterUser(
    val username: String,
    val expireAt: Long,
    val active: Boolean,
    val daysLeft: Int,
)

data class BoosterPlan(
    val id: String,
    val name: String,
    val days: Int,
    val price: Int,
)

data class PayMethod(
    val chain: String,
    val network: String,
    val address: String,
    val amount: String,
)

data class BoosterOrder(
    val id: String,
    val amount: Int,
    val payAmount: String,
    val hint: String,
    val methods: List<PayMethod>,
)

class BoosterApiException(val status: Int, message: String) : Exception(message)

object BoosterApi {
    private val client = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    private val mediaType = "application/json; charset=utf-8".toMediaType()

    private fun request(path: String, body: JSONObject?, token: String?): JSONObject {
        val builder = Request.Builder().url(BoosterConfig.baseUrl + path)
        if (token != null) builder.header("Authorization", "Bearer $token")
        if (body != null) {
            builder.post(body.toString().toRequestBody(mediaType))
        } else {
            builder.get()
        }
        client.newCall(builder.build()).execute().use { response ->
            val text = response.body?.string().orEmpty()
            val json = runCatching { JSONObject(text) }.getOrElse { JSONObject() }
            if (!response.isSuccessful) {
                throw BoosterApiException(
                    response.code,
                    json.optString("error").ifBlank { "网络错误 ${response.code}" }
                )
            }
            return json
        }
    }

    private fun parseUser(json: JSONObject): BoosterUser {
        val u = json.optJSONObject("user") ?: JSONObject()
        return BoosterUser(
            username = u.optString("username"),
            expireAt = u.optLong("expireAt"),
            active = u.optBoolean("active"),
            daysLeft = u.optInt("daysLeft"),
        )
    }

    fun register(username: String, password: String): Pair<String, BoosterUser> {
        val json = request(
            "/api/register",
            JSONObject().put("username", username).put("password", password),
            null
        )
        return json.optString("token") to parseUser(json)
    }

    fun login(username: String, password: String): Pair<String, BoosterUser> {
        val json = request(
            "/api/login",
            JSONObject().put("username", username).put("password", password),
            null
        )
        return json.optString("token") to parseUser(json)
    }

    fun me(token: String): BoosterUser = parseUser(request("/api/me", null, token))

    fun plans(): List<BoosterPlan> {
        val array = request("/api/plans", null, null).optJSONArray("plans") ?: return emptyList()
        return (0 until array.length()).map { i ->
            val o = array.getJSONObject(i)
            BoosterPlan(
                id = o.optString("id"),
                name = o.optString("name"),
                days = o.optInt("days"),
                price = o.optInt("price"),
            )
        }
    }

    fun redeem(token: String, code: String): BoosterUser = parseUser(
        request("/api/redeem", JSONObject().put("code", code), token)
    )

    fun createOrder(token: String, planId: String): BoosterOrder {
        val json = request("/api/pay/create", JSONObject().put("plan", planId), token)
        val o = json.optJSONObject("order") ?: JSONObject()
        val arr = json.optJSONArray("methods")
        val methods = if (arr == null) emptyList() else (0 until arr.length()).map { i ->
            val m = arr.getJSONObject(i)
            PayMethod(
                chain = m.optString("chain"),
                network = m.optString("network"),
                address = m.optString("address"),
                amount = m.optString("amount"),
            )
        }
        return BoosterOrder(
            id = o.optString("id"),
            amount = o.optInt("amount"),
            payAmount = o.optString("payAmount"),
            hint = json.optString("hint"),
            methods = methods,
        )
    }

    fun queryOrder(token: String, orderId: String): String {
        val json = request("/api/pay/query", JSONObject().put("order", orderId), token)
        return json.optString("status")
    }

    fun subscription(token: String): List<String> {
        val array = request("/api/sub", null, token).optJSONArray("links") ?: return emptyList()
        return (0 until array.length()).map { array.getString(it) }
    }
}
