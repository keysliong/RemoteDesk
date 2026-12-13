package com.rdesk.client;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/** Saved computers (address + token + preset) in SharedPreferences. */
public class HostStore {

    public static class Host {
        public String name = "";
        public String url = "";
        public String token = "";
        public int preset = Protocol.PRESET_BALANCED;

        public Host() {}

        public Host(String name, String url, String token, int preset) {
            this.name = name;
            this.url = url;
            this.token = token;
            this.preset = preset;
        }

        public String label() {
            if (name != null && !name.isEmpty()) return name;
            return url;
        }

        public JSONObject toJson() {
            JSONObject o = new JSONObject();
            try {
                o.put("name", name);
                o.put("url", url);
                o.put("token", token);
                o.put("preset", preset);
            } catch (Exception ignored) {
            }
            return o;
        }

        public static Host fromJson(JSONObject o) {
            Host h = new Host();
            h.name = o.optString("name", "");
            h.url = o.optString("url", "");
            h.token = o.optString("token", "");
            h.preset = o.optInt("preset", Protocol.PRESET_BALANCED);
            return h;
        }
    }

    private static final String PREFS = "rdesk";
    private static final String KEY_HOSTS = "hosts";
    private static final String KEY_LAST_URL = "last_url";
    private static final String KEY_LAST_TOKEN = "last_token";
    private static final String KEY_LAST_PRESET = "last_preset";

    private final SharedPreferences prefs;

    public HostStore(Context context) {
        prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    public List<Host> all() {
        List<Host> out = new ArrayList<>();
        try {
            JSONArray arr = new JSONArray(prefs.getString(KEY_HOSTS, "[]"));
            for (int i = 0; i < arr.length(); i++) {
                out.add(Host.fromJson(arr.getJSONObject(i)));
            }
        } catch (Exception ignored) {
        }
        return out;
    }

    public void save(Host host) {
        List<Host> hosts = all();
        for (int i = 0; i < hosts.size(); i++) {
            if (hosts.get(i).url.equalsIgnoreCase(host.url)) {
                hosts.set(i, host);
                persist(hosts);
                return;
            }
        }
        hosts.add(0, host);
        persist(hosts);
    }

    public void remove(String url) {
        List<Host> hosts = all();
        hosts.removeIf(h -> h.url.equalsIgnoreCase(url));
        persist(hosts);
    }

    private void persist(List<Host> hosts) {
        JSONArray arr = new JSONArray();
        for (Host h : hosts) arr.put(h.toJson());
        prefs.edit().putString(KEY_HOSTS, arr.toString()).apply();
    }

    // ------------------------------------------------------------- last used
    public void setLast(String url, String token, int preset) {
        prefs.edit()
                .putString(KEY_LAST_URL, url)
                .putString(KEY_LAST_TOKEN, token)
                .putInt(KEY_LAST_PRESET, preset)
                .apply();
    }

    public String lastUrl() {
        return prefs.getString(KEY_LAST_URL, "");
    }

    public String lastToken() {
        return prefs.getString(KEY_LAST_TOKEN, "");
    }

    public int lastPreset() {
        return prefs.getInt(KEY_LAST_PRESET, Protocol.PRESET_BALANCED);
    }
}
