package com.rdesk.client;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.os.Bundle;
import android.text.Editable;
import android.text.TextWatcher;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import androidx.appcompat.app.AppCompatActivity;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;

import org.json.JSONArray;
import org.json.JSONObject;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/** Full screen remote control surface. */
public class RemoteActivity extends AppCompatActivity implements RemoteView.Listener {

    public static final String EXTRA_URL = "url";
    public static final String EXTRA_TOKEN = "token";
    public static final String EXTRA_PRESET = "preset";

    private RemoteView remoteView;
    private TextView statusText;
    private EditText textInput;
    private LinearLayout keyRow;

    private WsClient ws;
    private String address;
    private String token;
    private int preset;

    private final ExecutorService decoder = new ThreadPoolExecutor(
            1, 1, 0L, TimeUnit.MILLISECONDS,
            new ArrayBlockingQueue<Runnable>(1),
            new ThreadPoolExecutor.DiscardOldestPolicy());

    private final Map<String, Button> modifierButtons = new LinkedHashMap<>();
    private final List<String> activeModifiers = new ArrayList<>();
    private final Paint drawPaint = new Paint();
    private Button holdButton;
    private Button keyboardButton;

    private boolean leftButtonDown = false;
    private boolean syncingText = false;
    private String lastText = "";
    private String hostName = "";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        setContentView(R.layout.activity_remote);

        address = getIntent().getStringExtra(EXTRA_URL);
        token = getIntent().getStringExtra(EXTRA_TOKEN);
        preset = getIntent().getIntExtra(EXTRA_PRESET, Protocol.PRESET_BALANCED);
        if (address == null) address = "";
        if (token == null) token = "";

        remoteView = findViewById(R.id.remoteView);
        statusText = findViewById(R.id.statusText);
        textInput = findViewById(R.id.textInput);
        keyRow = findViewById(R.id.keyRow);
        remoteView.setListener(this);

        hideSystemBars();
        buildKeys();
        setupTextInput();
        connect();
    }

    private void hideSystemBars() {
        WindowInsetsControllerCompat c =
                WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView());
        c.hide(WindowInsetsCompat.Type.systemBars());
        c.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
    }

    // ------------------------------------------------------------- connection
    private void connect() {
        setStatus("Подключение к " + Protocol.cleanAddress(address) + " …");
        ws = new WsClient(Protocol.wsUrl(address), token, new WsClient.Callback() {
            @Override
            public void onOpen() {
                runOnUiThread(() -> {
                    setStatus("Соединение установлено");
                    ws.send(Protocol.cfg(preset));
                    sendRefresh();
                });
            }

            @Override
            public void onFrame(byte[] data) {
                decodeFrame(data);
            }

            @Override
            public void onMessage(JSONObject json) {
                runOnUiThread(() -> handleMessage(json));
            }

            @Override
            public void onState(String state) {
                runOnUiThread(() -> setStatus(state));
            }
        });
        ws.connect();
    }

    private void handleMessage(JSONObject json) {
        String type = json.optString("t");
        if ("hello".equals(type)) {
            hostName = json.optString("host", "");
            setStatus("Подключено: " + hostName);
        } else if ("stats".equals(type)) {
            double fps = json.optDouble("fps", 0);
            double kbps = json.optDouble("kbps", 0);
            String err = json.optString("error", "");
            int w = remoteView.frame() == null ? 0 : remoteView.frame().getWidth();
            int h = remoteView.frame() == null ? 0 : remoteView.frame().getHeight();
            String text = String.format(java.util.Locale.US, "%.0f fps · %.0f KB/s · %d×%d", fps, kbps, w, h);
            if (!hostName.isEmpty()) text = hostName + " · " + text;
            if (!err.isEmpty()) text += " · " + err;
            setStatus(text);
        }
    }

    private void setStatus(String text) {
        statusText.setText(text);
    }

    private void decodeFrame(byte[] data) {
        if (decoder.isShutdown()) return;
        decoder.execute(() -> {
            try {
                ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.BIG_ENDIAN);
                int headerLen = buf.getInt();
                if (headerLen <= 0 || headerLen > data.length - 4) return;
                String json = new String(data, 4, headerLen, StandardCharsets.UTF_8);
                JSONObject head = new JSONObject(json);
                Bitmap patch = BitmapFactory.decodeByteArray(data, 4 + headerLen, data.length - 4 - headerLen);
                if (patch == null) return;
                final int x = head.optInt("x", 0);
                final int y = head.optInt("y", 0);
                final int sw = head.optInt("sw", patch.getWidth());
                final int sh = head.optInt("sh", patch.getHeight());
                runOnUiThread(() -> applyPatch(patch, x, y, sw, sh));
            } catch (Exception ignored) {
            }
        });
    }

    /** Blits a full frame or a dirty rectangle into the persistent screen bitmap. */
    private void applyPatch(Bitmap patch, int x, int y, int sw, int sh) {
        Bitmap buffer = remoteView.frame();
        boolean fresh = false;
        if (buffer == null || buffer.getWidth() != sw || buffer.getHeight() != sh || !buffer.isMutable()) {
            buffer = Bitmap.createBitmap(sw, sh, Bitmap.Config.ARGB_8888);
            remoteView.setFrame(buffer);
            fresh = true;
        }
        if (fresh && (x != 0 || y != 0)) {
            // a patch without a matching base frame - ask for a full one
            patch.recycle();
            sendRefresh();
            return;
        }
        Canvas canvas = new Canvas(buffer);
        drawPaint.setFilterBitmap(false);
        canvas.drawBitmap(patch, x, y, drawPaint);
        patch.recycle();
        remoteView.invalidateFrame();
    }

    // ------------------------------------------------------------------ input
    @Override
    public void onPointer(float nx, float ny, String action, String button) {
        if (ws == null) return;
        try {
            JSONObject o = new JSONObject();
            o.put("t", "mouse");
            o.put("x", nx);
            o.put("y", ny);
            o.put("action", action);
            o.put("button", button);
            ws.send(o);
        } catch (Exception ignored) {
        }
    }

    @Override
    public void onWheel(int delta) {
        if (ws == null) return;
        try {
            JSONObject o = new JSONObject();
            o.put("t", "mouse");
            o.put("action", "wheel");
            o.put("dy", delta);
            ws.send(o);
        } catch (Exception ignored) {
        }
    }

    private void sendRefresh() {
        try {
            JSONObject o = new JSONObject();
            o.put("t", "refresh");
            ws.send(o);
        } catch (Exception ignored) {
        }
    }

    private void sendKey(String name) {
        if (ws == null) return;
        try {
            JSONObject o = new JSONObject();
            o.put("t", "key");
            o.put("name", name);
            JSONArray mods = new JSONArray();
            for (String m : activeModifiers) mods.put(m);
            o.put("mods", mods);
            ws.send(o);
        } catch (Exception ignored) {
        }
    }

    private void sendMouseCommand(String action, String button) {
        if (ws == null) return;
        try {
            JSONObject o = new JSONObject();
            o.put("t", "mouse");
            o.put("action", action);
            o.put("button", button);
            ws.send(o);
        } catch (Exception ignored) {
        }
    }

    // --------------------------------------------------------------- key row
    private void buildKeys() {
        addKey("⌨", "__kbd");
        addKey("ЛКМ", "__hold");
        addKey("ПКМ", "__rclick");
        addKey("Esc", "esc");
        addKey("Tab", "tab");
        addKey("⏎", "enter");
        addKey("⌫", "backspace");
        addKey("Del", "delete");
        addKey("Ctrl", "ctrl");
        addKey("Alt", "alt");
        addKey("Shift", "shift");
        addKey("⊞", "win");
        addKey("←", "left");
        addKey("↑", "up");
        addKey("↓", "down");
        addKey("→", "right");
        addKey("F5", "f5");
        addKey("⤢", "__fit");
        addKey("✕", "__exit");
    }

    private void addKey(String label, String action) {
        int pad = (int) (10 * getResources().getDisplayMetrics().density);
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        b.setTextColor(0xFFFFFFFF);
        b.setBackgroundResource(R.drawable.key_bg);
        b.setPadding(pad, 0, pad, 0);
        b.setMinWidth(0);
        b.setMinimumWidth(0);
        b.setMinHeight(0);
        b.setMinimumHeight(0);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, (int) (40 * getResources().getDisplayMetrics().density));
        lp.setMarginEnd((int) (5 * getResources().getDisplayMetrics().density));
        b.setLayoutParams(lp);
        b.setStateListAnimator(null);

        boolean isModifier = action.equals("ctrl") || action.equals("alt")
                || action.equals("shift") || action.equals("win");
        if (isModifier) modifierButtons.put(action, b);
        if ("__hold".equals(action)) holdButton = b;
        if ("__kbd".equals(action)) keyboardButton = b;

        b.setOnClickListener(v -> onKeyClicked(label, action, b));
        keyRow.addView(b);
    }

    private void onKeyClicked(String label, String action, Button button) {
        switch (action) {
            case "__kbd":
                toggleKeyboard();
                return;
            case "__hold":
                toggleLeftButton();
                return;
            case "__rclick":
                sendMouseCommand("click", "right");
                return;
            case "__fit":
                remoteView.toggleFit();
                button.setText(remoteView.isFillMode() ? "⤡" : "⤢");
                return;
            case "__exit":
                finish();
                return;
            case "ctrl":
            case "alt":
            case "shift":
            case "win":
                toggleModifier(action, button);
                return;
            default:
                sendKey(action);
        }
    }

    private void toggleModifier(String name, Button button) {
        if (activeModifiers.contains(name)) {
            activeModifiers.remove(name);
            button.setSelected(false);
        } else {
            activeModifiers.add(name);
            button.setSelected(true);
        }
    }

    private void toggleLeftButton() {
        leftButtonDown = !leftButtonDown;
        sendMouseCommand(leftButtonDown ? "down" : "up", "left");
        if (holdButton != null) {
            holdButton.setText(leftButtonDown ? "ОТП" : "ЛКМ");
            holdButton.setSelected(leftButtonDown);
        }
    }

    // ------------------------------------------------------------ text input
    private void setupTextInput() {
        textInput.addTextChangedListener(new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {
            }

            @Override
            public void onTextChanged(CharSequence s, int start, int before, int count) {
            }

            @Override
            public void afterTextChanged(Editable s) {
                if (syncingText) return;
                applyTextDiff(s.toString());
            }
        });
    }

    private void applyTextDiff(String current) {
        int common = 0;
        int max = Math.min(lastText.length(), current.length());
        while (common < max && lastText.charAt(common) == current.charAt(common)) common++;
        int toDelete = lastText.length() - common;
        for (int i = 0; i < toDelete; i++) sendKey("backspace");
        String inserted = current.substring(common);
        if (!inserted.isEmpty()) {
            try {
                JSONObject o = new JSONObject();
                o.put("t", "text");
                o.put("value", inserted);
                ws.send(o);
            } catch (Exception ignored) {
            }
        }
        lastText = current;
        if (current.length() > 80) {
            syncingText = true;
            textInput.setText("");
            lastText = "";
            syncingText = false;
        }
    }

    private void toggleKeyboard() {
        if (textInput.getVisibility() == View.VISIBLE) {
            textInput.setVisibility(View.GONE);
            InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
            if (imm != null) imm.hideSoftInputFromWindow(textInput.getWindowToken(), 0);
            textInput.clearFocus();
        } else {
            textInput.setVisibility(View.VISIBLE);
            textInput.requestFocus();
            InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
            if (imm != null) imm.showSoftInput(textInput, InputMethodManager.SHOW_IMPLICIT);
        }
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        int code = event.getKeyCode();
        String mapped = null;
        switch (code) {
            case KeyEvent.KEYCODE_ENTER: mapped = "enter"; break;
            case KeyEvent.KEYCODE_TAB: mapped = "tab"; break;
            case KeyEvent.KEYCODE_ESCAPE: mapped = "esc"; break;
            case KeyEvent.KEYCODE_DEL: mapped = "backspace"; break;
            case KeyEvent.KEYCODE_FORWARD_DEL: mapped = "delete"; break;
            case KeyEvent.KEYCODE_DPAD_UP: mapped = "up"; break;
            case KeyEvent.KEYCODE_DPAD_DOWN: mapped = "down"; break;
            case KeyEvent.KEYCODE_DPAD_LEFT: mapped = "left"; break;
            case KeyEvent.KEYCODE_DPAD_RIGHT: mapped = "right"; break;
            case KeyEvent.KEYCODE_F5: mapped = "f5"; break;
            default: break;
        }
        if (mapped != null && event.getAction() == KeyEvent.ACTION_DOWN) {
            sendKey(mapped);
            return true;
        }
        return super.dispatchKeyEvent(event);
    }

    @Override
    public void onBackPressed() {
        if (textInput.getVisibility() == View.VISIBLE) {
            toggleKeyboard();
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        if (leftButtonDown) sendMouseCommand("up", "left");
        if (ws != null) ws.close();
        decoder.shutdownNow();
        Bitmap bmp = remoteView.frame();
        if (bmp != null && !bmp.isRecycled()) bmp.recycle();
        super.onDestroy();
    }
}
