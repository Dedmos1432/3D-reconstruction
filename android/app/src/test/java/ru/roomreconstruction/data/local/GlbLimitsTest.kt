package ru.roomreconstruction.data.local

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class GlbLimitsTest {
    @Test
    fun exactLimitInBytesIsAllowed() {
        GlbVerifier.checkSize(67_108_864L)
        val failure = assertThrows(ModelTooLarge::class.java) {
            GlbVerifier.checkSize(67_108_865L)
        }
        assertEquals(67_108_865L, failure.bytes)
    }

    @Test
    fun eachAtlasDimensionIsChecked() {
        GlbVerifier.checkAtlas(4096, 4096)
        val wide = assertThrows(AtlasTooLarge::class.java) {
            GlbVerifier.checkAtlas(4097, 1)
        }
        val tall = assertThrows(AtlasTooLarge::class.java) {
            GlbVerifier.checkAtlas(1, 4097)
        }
        assertEquals(4097, wide.width)
        assertEquals(4097, tall.height)
    }
}
