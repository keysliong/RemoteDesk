package com.rdesk.client;

import org.json.JSONObject;

/** Shared protocol helpers and stream presets. */
public final class Protocol {
    public static final int PRESET_SAVER = 0;
    public static final int PRESET_BALANCED = 1;
    public static final int PRESET_SHARP = 2;

    private Protocol() {}

    public static int maxWidth(int preset) {
        switch (preset) {
            case PRESET_SAVER: return 960;
            case PRESET_SHARP: return 1600;
            default: return 1280;
        }
    }

    public static int quality(int preset) {
        switch (preset) {
            case PRESET_SAVER: return 45;
            case PRESET_SHARP: return 72;
            default: return 60;
        }
    }

    public static int fps(int preset) {
        switch (preset) {
            case PRESET_SAVER: return 15;
            case PRESET_SHARP: return 30;
            default: return 25;
        }
    }

    public static String presetName(int preset) {
        switch (preset) {
            case PRESET_SAVER: return "Экономный";
            case PRESET_SHARP: return "Максимум качества";
            default: return "Сбалансированный";
        }
    }

    /** "https://host" -> "wss://host/ws", "http://ip:port" -> "ws://ip:port/ws". */
    public static String wsUrl(String address) {
        String a = address == null ? "" : address.trim();
        int hash = a.indexOf('#');
        if (hash >= 0) a = a.substring(0, hash);
        String base;
        if (a.startsWith("https://")) base = "wss://" + a.substring(8);
        else if (a.startsWith("http://")) base = "ws://" + a.substring(7);
        else if (a.startsWith("wss://") || a.startsWith("ws://")) base = a;
        else base = "wss://" + a; // public tunnels are https
        while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
        if (base.endsWith("/ws")) return base;
        return base + "/ws";
    }

    /** Token typed after '#' in the address, or null. */
    public static String tokenFromAddress(String address) {
        if (address == null) return null;
        int hash = address.indexOf('#');
        if (hash < 0 || hash + 1 >= address.length()) return null;
        String t = address.substring(hash + 1).trim();
        int amp = t.indexOf('&');
        return amp > 0 ? t.substring(0, amp) : t;
    }

    /** Address without the token part. */
    public static String cleanAddress(String address) {
        if (address == null) return "";
        int hash = address.indexOf('#');
        return (hash < 0 ? address : address.substring(0, hash)).trim();
    }

    public static JSONObject cfg(int preset) {
        JSONObject o = new JSONObject();
        try {
            o.put("t", "cfg");
            o.put("max_width", maxWidth(preset));
            o.put("quality", quality(preset));
            o.put("fps", fps(preset));
            o.put("fmt", "jpeg");
        } catch (Exception ignored) {
        }
        return o;
    }
}
