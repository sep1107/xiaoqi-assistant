package io.github.sep1107.s1voice;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;

/** Visible messages and a separate staging area for gaps after reconnect. */
final class Timeline {
    static final class Item {
        final String id, role, text;
        final long at;
        Item(String id, String role, String text, long at) {
            this.id=id; this.role=role; this.text=text; this.at=at;
        }
    }

    final ArrayList<Item> rows = new ArrayList<>();
    private final ArrayList<Item> gap = new ArrayList<>();
    String before = "", tag = "";

    Item last() { return rows.isEmpty() ? null : rows.get(rows.size()-1); }

    boolean tailChanged(Item previous) {
        Item current = last();
        return current!=null && (previous==null || !current.id.equals(previous.id)
                || !current.text.equals(previous.text));
    }

    int index(String id) {
        for (int i=0; i<rows.size(); i++) if (rows.get(i).id.equals(id)) return i;
        return -1;
    }

    void reset() {
        rows.clear();
        before = tag = "";
        gap.clear();
    }

    private static void append(List<Item> dest, List<Item> source) {
        HashSet<String> seen = new HashSet<>();
        for (Item m : dest) seen.add(m.id);
        for (Item m : source) if (seen.add(m.id)) dest.add(m);
    }

    void older(List<Item> page, String cursor) {
        ArrayList<Item> merged = new ArrayList<>();
        append(merged, page);
        append(merged, rows);
        rows.clear();
        rows.addAll(merged);
        before = cursor;
    }

    // Return a cursor if we need another page before the old and new ranges overlap.
    String refresh(List<Item> page, String cursor, boolean first) {
        if (first) gap.clear();
        ArrayList<Item> merged = new ArrayList<>();
        append(merged, page);
        append(merged, gap);
        int start = -1;
        for (Item m : page) {
            start = index(m.id);
            if (start >= 0) break;
        }
        if (!rows.isEmpty() && start < 0 && !cursor.isEmpty() && merged.size() < 200) {
            gap.clear();
            gap.addAll(merged);
            return cursor;
        }
        if (!merged.isEmpty() || rows.isEmpty()) {
            if (start <= 0 || cursor.isEmpty()) {
                rows.clear();
                before = cursor;
            } else {
                rows.subList(start, rows.size()).clear();
            }
            append(rows, merged);
        }
        gap.clear();
        return "";
    }
}
