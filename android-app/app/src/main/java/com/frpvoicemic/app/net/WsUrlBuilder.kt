package com.frpvoicemic.app.net

import java.net.URLEncoder
import java.nio.charset.StandardCharsets

object WsUrlBuilder {
    fun build(rawInput: String, token: String): String {
        var value = rawInput.trim()
        require(value.isNotEmpty()) { "Server address is empty" }

        value = when {
            value.startsWith("http://", ignoreCase = true) -> "ws://" + value.substring(7)
            value.startsWith("https://", ignoreCase = true) -> "wss://" + value.substring(8)
            value.startsWith("ws://", ignoreCase = true) -> value
            value.startsWith("wss://", ignoreCase = true) -> value
            else -> "ws://$value"
        }

        val fragmentIndex = value.indexOf('#')
        if (fragmentIndex >= 0) {
            value = value.substring(0, fragmentIndex)
        }

        val queryIndex = value.indexOf('?')
        var base = if (queryIndex >= 0) value.substring(0, queryIndex) else value
        val existingQuery = if (queryIndex >= 0) value.substring(queryIndex + 1) else ""

        val schemeEnd = base.indexOf("://") + 3
        val pathStart = base.indexOf('/', schemeEnd)
        if (pathStart < 0 || pathStart == base.length - 1) {
            base = base.trimEnd('/') + "/ws"
        }

        val encodedToken = URLEncoder.encode(token, StandardCharsets.UTF_8.name())
            .replace("+", "%20")
        val tokenQuery = "token=$encodedToken"
        val query = if (existingQuery.isEmpty()) tokenQuery else "$existingQuery&$tokenQuery"
        return "$base?$query"
    }
}
