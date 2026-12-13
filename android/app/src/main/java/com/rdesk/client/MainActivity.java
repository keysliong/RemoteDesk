package com.rdesk.client;

import android.content.Intent;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.Spinner;
import android.widget.TextView;

import androidx.appcompat.app.AppCompatActivity;

import com.google.android.material.textfield.TextInputEditText;

import java.util.List;

public class MainActivity extends AppCompatActivity {

    private TextInputEditText urlInput;
    private TextInputEditText tokenInput;
    private Spinner presetSpinner;
    private LinearLayout hostList;
    private TextView statusText;
    private HostStore store;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        store = new HostStore(this);
        urlInput = findViewById(R.id.urlInput);
        tokenInput = findViewById(R.id.tokenInput);
        presetSpinner = findViewById(R.id.presetSpinner);
        hostList = findViewById(R.id.hostList);
        statusText = findViewById(R.id.statusText);

        ArrayAdapter<CharSequence> adapter = ArrayAdapter.createFromResource(
                this, R.array.presets, android.R.layout.simple_spinner_item);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        presetSpinner.setAdapter(adapter);

        urlInput.setText(store.lastUrl());
        tokenInput.setText(store.lastToken());
        presetSpinner.setSelection(Math.max(0, Math.min(2, store.lastPreset())));

        findViewById(R.id.connectButton).setOnClickListener(v -> attemptConnect());
        findViewById(R.id.saveButton).setOnClickListener(v -> saveCurrent());

        applyLaunchLink(getIntent());
        refreshHosts();
    }

    @Override
    protected void onNewIntent(android.content.Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        applyLaunchLink(intent);
    }

    /** Supports `adb shell am start ... -e link https://host#token` and rdesk:// links. */
    private void applyLaunchLink(Intent intent) {
        if (intent == null) return;
        String link = intent.getStringExtra("link");
        if (link == null && intent.getData() != null) {
            link = intent.getData().toString();
            if (link.startsWith("rdesk://")) {
                link = "https://" + link.substring("rdesk://".length());
            }
        }
        if (link == null || link.isEmpty()) return;
        urlInput.setText(link);
        String fromLink = Protocol.tokenFromAddress(link);
        if (fromLink != null && !fromLink.isEmpty()) {
            tokenInput.setText(fromLink);
        }
        intent.removeExtra("link");
        attemptConnect();
    }

    private String currentAddress() {
        CharSequence raw = urlInput.getText();
        return raw == null ? "" : raw.toString().trim();
    }

    private String currentToken() {
        CharSequence raw = tokenInput.getText();
        return raw == null ? "" : raw.toString().trim();
    }

    private void attemptConnect() {
        String address = currentAddress();
        if (address.isEmpty()) {
            setStatus("Укажите адрес компьютера");
            return;
        }
        String token = currentToken();
        String fromAddress = Protocol.tokenFromAddress(address);
        if (fromAddress != null && !fromAddress.isEmpty()) {
            token = fromAddress;
            tokenInput.setText(token);
        }
        address = Protocol.cleanAddress(address);
        if (token.isEmpty()) {
            setStatus("Нужен код доступа (токен) — он печатается на ПК");
            return;
        }
        int preset = presetSpinner.getSelectedItemPosition();
        store.setLast(address, token, preset);
        setStatus("");

        Intent intent = new Intent(this, RemoteActivity.class);
        intent.putExtra(RemoteActivity.EXTRA_URL, address);
        intent.putExtra(RemoteActivity.EXTRA_TOKEN, token);
        intent.putExtra(RemoteActivity.EXTRA_PRESET, preset);
        startActivity(intent);
    }

    private void saveCurrent() {
        String address = Protocol.cleanAddress(currentAddress());
        String token = currentToken().isEmpty()
                ? Protocol.tokenFromAddress(currentAddress())
                : currentToken();
        if (address.isEmpty() || token == null || token.isEmpty()) {
            setStatus("Для сохранения нужны адрес и токен");
            return;
        }
        String name = address.replaceFirst("^[a-zA-Z]+://", "").replaceAll("/.*$", "");
        store.save(new HostStore.Host(name, address, token, presetSpinner.getSelectedItemPosition()));
        refreshHosts();
        setStatus("Сохранено");
    }

    private void refreshHosts() {
        hostList.removeAllViews();
        List<HostStore.Host> hosts = store.all();
        if (hosts.isEmpty()) {
            TextView empty = new TextView(this);
            empty.setText("Пока пусто");
            empty.setTextColor(0xFF6B7488);
            empty.setPadding(0, dp(8), 0, dp(8));
            hostList.addView(empty);
            return;
        }
        for (HostStore.Host host : hosts) {
            hostList.addView(buildHostRow(host));
        }
    }

    private View buildHostRow(final HostStore.Host host) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setBackgroundResource(R.drawable.key_bg);
        row.setPadding(dp(14), dp(10), dp(8), dp(10));

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams textsLp = new LinearLayout.LayoutParams(0,
                LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        texts.setLayoutParams(textsLp);

        TextView title = new TextView(this);
        title.setText(host.label());
        title.setTextColor(0xFFFFFFFF);
        title.setTextSize(14f);

        TextView sub = new TextView(this);
        sub.setText(Protocol.presetName(host.preset) + " · " + host.token.substring(0, Math.min(6, host.token.length())) + "…");
        sub.setTextColor(0xFF8A93A8);
        sub.setTextSize(11f);

        texts.addView(title);
        texts.addView(sub);
        row.addView(texts);

        Button remove = new Button(this);
        remove.setText("✕");
        remove.setAllCaps(false);
        remove.setTextColor(0xFFFF8A8A);
        remove.setBackgroundColor(0x00000000);
        remove.setMinWidth(0);
        remove.setMinimumWidth(dp(44));
        remove.setOnClickListener(v -> {
            store.remove(host.url);
            refreshHosts();
        });
        row.addView(remove);

        LinearLayout.LayoutParams rowLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        rowLp.bottomMargin = dp(8);
        row.setLayoutParams(rowLp);

        row.setOnClickListener(v -> {
            urlInput.setText(host.url);
            tokenInput.setText(host.token);
            presetSpinner.setSelection(Math.max(0, Math.min(2, host.preset)));
            attemptConnect();
        });
        return row;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private void setStatus(String text) {
        statusText.setText(text);
    }
}
