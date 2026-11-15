package com.voicephishing.trainer

import android.os.SystemClock
import android.view.KeyEvent

// One event when both keys are held within 500 ms. Both must be released before
// another chord; auto-repeat and delayed delivery cannot generate extra presses.
object VolumeChordState {
    var enabled = false
        set(value) { field = value; reset() }
    var listener: ((Long) -> Unit)? = null
    private val down = mutableSetOf<Int>()
    private var firstDown = 0L
    private var detected = false

    fun reset() { down.clear(); detected = false }

    fun handle(event: KeyEvent) {
        if (!enabled || event.keyCode !in setOf(KeyEvent.KEYCODE_VOLUME_UP, KeyEvent.KEYCODE_VOLUME_DOWN)) return
        if (event.action == KeyEvent.ACTION_UP) {
            down.remove(event.keyCode)
            if (down.isEmpty()) detected = false
        } else if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) {
            if (down.isEmpty()) firstDown = event.eventTime
            down.add(event.keyCode)
            if (down.size == 2 && !detected && event.eventTime - firstDown in 0L..500L) {
                detected = true
                // KeyEvent is uptime-based. Preserve the OS event time rather than
                // timestamping receipt after a delayed JavaScript bridge callback.
                listener?.invoke(System.currentTimeMillis() - (SystemClock.uptimeMillis() - event.eventTime))
            }
        }
    }
}
