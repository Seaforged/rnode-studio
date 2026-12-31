package org.json;

import java.util.ArrayList;
import java.util.List;

public class JSONArray {
    final List<Object> values = new ArrayList<>();
    public int length() { return values.size(); }
    public JSONObject optJSONObject(int index) {
        Object value = index >= 0 && index < values.size() ? values.get(index) : null;
        return value instanceof JSONObject ? (JSONObject) value : null;
    }
}
