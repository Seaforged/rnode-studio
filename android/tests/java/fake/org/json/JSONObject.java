package org.json;

import java.util.LinkedHashMap;
import java.util.Map;

/** JVM test fake of the Android org.json subset MessengerHost reads, with a parser for scripted replies. */
public class JSONObject {
    public static final Object NULL = new Object() { @Override public String toString() { return "null"; } };
    final Map<String, Object> values = new LinkedHashMap<>();

    public JSONObject() {}
    public JSONObject put(String name, Object value) {
        if (value == null) values.remove(name);
        else values.put(name, value);
        return this;
    }
    public long optLong(String name) {
        Object value = values.get(name);
        return value instanceof Number ? ((Number) value).longValue() : 0L;
    }
    public JSONObject(Map<?, ?> copy) { copy.forEach((k, v) -> values.put(String.valueOf(k), v)); }
    public JSONObject(String json) {
        Parser parser = new Parser(json);
        Object value = parser.value();
        parser.space();
        if (!(value instanceof JSONObject) || parser.at < json.length()) throw new IllegalArgumentException("Not a JSON object");
        values.putAll(((JSONObject) value).values);
    }

    public boolean has(String name) { return values.containsKey(name); }
    public Object opt(String name) { return values.get(name); }
    public boolean optBoolean(String name) { return optBoolean(name, false); }
    public boolean optBoolean(String name, boolean fallback) {
        Object value = values.get(name);
        return value instanceof Boolean ? (Boolean) value : fallback;
    }
    public String optString(String name) { return optString(name, ""); }
    public String optString(String name, String fallback) {
        Object value = values.get(name);
        return value == null ? fallback : String.valueOf(value);
    }
    public JSONArray optJSONArray(String name) {
        Object value = values.get(name);
        return value instanceof JSONArray ? (JSONArray) value : null;
    }

    public JSONObject optJSONObject(String name) {
        Object value = values.get(name);
        return value instanceof JSONObject ? (JSONObject) value : null;
    }
    public int length() { return values.size(); }
    public java.util.Iterator<String> keys() { return values.keySet().iterator(); }

    private static final class Parser {
        final String text;
        int at;
        Parser(String text) { this.text = text; }

        void space() { while (at < text.length() && Character.isWhitespace(text.charAt(at))) at++; }
        boolean next(char c) { space(); if (at < text.length() && text.charAt(at) == c) { at++; return true; } return false; }
        void need(char c) { if (!next(c)) throw new IllegalArgumentException("Expected " + c + " at " + at); }

        Object value() {
            if (next('{')) {
                JSONObject object = new JSONObject();
                if (next('}')) return object;
                do { space(); String key = string(); need(':'); object.values.put(key, value()); } while (next(','));
                need('}');
                return object;
            }
            if (next('[')) {
                JSONArray array = new JSONArray();
                if (next(']')) return array;
                do array.values.add(value()); while (next(','));
                need(']');
                return array;
            }
            if (text.startsWith("\"", at)) return string();
            for (String word : new String[]{"true", "false", "null"}) {
                if (text.startsWith(word, at)) { at += word.length(); return word.equals("null") ? NULL : Boolean.valueOf(word); }
            }
            int start = at;
            while (at < text.length() && "+-.0123456789eE".indexOf(text.charAt(at)) >= 0) at++;
            String number = text.substring(start, at);
            if (number.isEmpty()) throw new IllegalArgumentException("Unexpected text at " + at);
            return number.matches("-?[0-9]+") ? (Object) Long.valueOf(number) : Double.valueOf(number);
        }

        String string() {
            need('"');
            StringBuilder out = new StringBuilder();
            for (char c; (c = text.charAt(at++)) != '"'; ) {
                if (c == '\\') {
                    c = text.charAt(at++);
                    if (c == 'n') c = '\n';
                    else if (c == 'u') { c = (char) Integer.parseInt(text.substring(at, at + 4), 16); at += 4; }
                }
                out.append(c);
            }
            return out.toString();
        }
    }
}
