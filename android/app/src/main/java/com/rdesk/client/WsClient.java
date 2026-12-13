package com.rdesk.client;

import android.os.Handler;
import android.os.Looper;

import androidx.annotation.NonNull;

import org.json.JSONObject;

import java.util.concurrent.TimeUnit;

import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;
import okhttp3.WebSocket;
import okhttp3.WebSocketListener;

/** Websocket transport with automatic reconnects. */
public class WsClient {

    public interface Callback {
        void onOpen();

        void onFrame(byte[] data);

        void onMessage(JSONObject json);

        void onState(String state);
    }

    private final String url;
    private final String token;
    private final Callback callback;
    private final OkHttpClient client;
    private final Handler main = new Handler(Looper.getMainLooper());

    private volatile WebSocket socket;
    private volatile boolean closedByUser;
    private int attempt;

    public WsClient(String url, String token, Callback callback) {
        this.url = url;
        this.token = token;
        this.callback = callback;
        this.client = new OkHttpClient.Builder()
                .pingInterval(20, TimeUnit.SECONDS)
                .connectTimeout(15, TimeUnit.SECONDS)
                .readTimeout(0, TimeUnit.MILLISECONDS)
                .writeTimeout(15, TimeUnit.SECONDS)
                .retryOnConnectionFailure(true)
                .build();
    }

    public void connect() {
        closedByUser = false;
        open();
    }

    private void open() {
        Request.Builder rb = new Request.Builder().url(url).header("User-Agent", "RemoteDesk-Android");
        if (token != null && !token.isEmpty()) {
            rb.header("Authorization", "Bearer " + token);
        }
        final Request request = rb.build();
        socket = client.newWebSocket(request, new WebSocketListener() {
            @Override
            public void onOpen(@NonNull WebSocket webSocket, @NonNull Response response) {
                attempt = 0;
                callback.onState("connected");
                callback.onOpen();
            }

            @Override
            public void onMessage(@NonNull WebSocket webSocket, @NonNull String text) {
                try {
                    callback.onMessage(new JSONObject(text));
                } catch (Exception ignored) {
                }
            }

            @Override
            public void onMessage(@NonNull WebSocket webSocket, @NonNull okio.ByteString bytes) {
                callback.onFrame(bytes.toByteArray());
            }

            @Override
            public void onFailure(@NonNull WebSocket webSocket, @NonNull Throwable t, Response response) {
                if (closedByUser) return;
                String detail = response != null ? ("HTTP " + response.code()) : t.getMessage();
                callback.onState("Ошибка: " + detail + " — переподключение…");
                scheduleReconnect();
            }

            @Override
            public void onClosed(@NonNull WebSocket webSocket, int code, @NonNull String reason) {
                if (closedByUser) return;
                callback.onState("Соединение закрыто (" + code + ") — переподключение…");
                scheduleReconnect();
            }
        });
    }

    private void scheduleReconnect() {
        int delay = Math.min(8000, 500 * (1 << Math.min(attempt, 4)));
        attempt++;
        main.postDelayed(() -> {
            if (!closedByUser) open();
        }, delay);
    }

    public void send(JSONObject message) {
        WebSocket ws = socket;
        if (ws != null) ws.send(message.toString());
    }

    public void close() {
        closedByUser = true;
        WebSocket ws = socket;
        if (ws != null) ws.close(1000, "bye");
        client.dispatcher().executorService().shutdown();
    }
}
