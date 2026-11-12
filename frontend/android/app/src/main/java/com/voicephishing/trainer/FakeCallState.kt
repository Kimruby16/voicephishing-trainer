package com.voicephishing.trainer

// 전화로 앱이 열렸다는 사실을 웹이 준비될 때까지 보관한다.
// 앱이 꺼져 있다가 켜지면 이벤트가 웹보다 먼저 올 수 있어서, 웹이 getLaunchState()로 다시 물어본다.
object FakeCallState {
    // id: 같은 전화가 이벤트와 getLaunchState() 두 경로로 웹에 가도 한 번만 처리하게 하는 값
    data class Call(val callerName: String, val callerNumber: String, val id: Long = System.currentTimeMillis())

    var pendingCall: Call? = null
        private set

    var listener: ((Call) -> Unit)? = null

    // 앱 화면이 사용자에게 보이는 중인지. 보이는 중이면 OS가 전체 화면 수신을 띄우지 않아서 직접 처리한다.
    @Volatile
    var appVisible = false

    // 훈련·튜토리얼 중이면 예약 시각이 되어도 전화를 띄우지 않는다 (웹이 화면을 옮길 때 알려준다).
    @Volatile
    var busy = false

    fun incoming(call: Call) {
        pendingCall = call
        listener?.invoke(call)
    }

    fun clear() {
        pendingCall = null
    }
}
