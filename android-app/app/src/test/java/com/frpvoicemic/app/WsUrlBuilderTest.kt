package com.frpvoicemic.app

import com.frpvoicemic.app.net.WsUrlBuilder
import okhttp3.Request
import org.junit.Assert.assertEquals
import org.junit.Test

class WsUrlBuilderTest {

    @Test
    fun bareHostAndPortGetsWsAndPath() {
        assertEquals(
            "ws://1.2.3.4:18765/ws?token=abc",
            WsUrlBuilder.build("1.2.3.4:18765", "abc")
        )
    }

    @Test
    fun explicitWsUrlKeepsPath() {
        assertEquals(
            "ws://1.2.3.4:18765/ws?token=abc",
            WsUrlBuilder.build("ws://1.2.3.4:18765/ws", "abc")
        )
    }

    @Test
    fun secureUrlAndExistingQueryArePreserved() {
        assertEquals(
            "wss://mic.example.com/ws?room=1&token=a%20b",
            WsUrlBuilder.build("https://mic.example.com/ws?room=1", "a b")
        )
    }

    @Test
    fun okHttpParsesGeneratedUrlForWebSocketUpgrade() {
        val request = Request.Builder()
            .url(WsUrlBuilder.build("1.2.3.4:18765", "abc"))
            .build()
        assertEquals("http", request.url.scheme)
        assertEquals("/ws", request.url.encodedPath)
        assertEquals("token=abc", request.url.query)
    }
}
