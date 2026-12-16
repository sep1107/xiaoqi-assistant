package io.github.sep1107.s1voice;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

final class Routes {
    private static final String USB = "127.0.0.1";

    // Parse literals without a resolver. A single "::" must stand for at least one group.
    private static boolean tailnetV6(String host) {
        if (host.length() > 39 || !host.startsWith("fd7a:115c:a1e0:")) return false;
        String[] sides = host.split("::", -1);
        if (sides.length > 2) return false;
        int groups = 0;
        for (String side : sides) {
            if (side.isEmpty()) continue;
            for (String group : side.split(":", -1)) {
                if (!group.matches("[0-9a-f]{1,4}")) return false;
                groups++;
            }
        }
        return sides.length == 1 ? groups == 8 : groups < 8;
    }

    // Only literal private LAN addresses and the paired Tailscale address are candidates.
    static String kind(String host) {
        if (USB.equals(host)) return "usb";
        if (host.indexOf(':') >= 0) return tailnetV6(host) ? "remote" : "";
        String[] parts = host.split("\\.", -1);
        if (parts.length != 4) return "";
        for (String part : parts) {
            if (!part.matches("0|[1-9][0-9]{0,2}") || Integer.parseInt(part) > 255) return "";
        }
        int a = Integer.parseInt(parts[0]), b = Integer.parseInt(parts[1]);
        if (a == 10 || (a == 172 && b >= 16 && b <= 31) || (a == 192 && b == 168)) return "local";
        return a == 100 && b >= 64 && b <= 127 ? "remote" : "";
    }

    static Set<String> lan(List<String> learned, List<String> paired) {
        Set<String> result = new LinkedHashSet<>();
        if (paired.isEmpty()) return result;  // A deliberately remote-only pairing.
        for (String host : learned) if ("local".equals(kind(host))) result.add(host);
        for (String host : paired) if ("local".equals(kind(host))) result.add(host);
        return result;
    }

    static Set<String> ordered(List<String> learned, List<String> paired, String remote) {
        Set<String> result = lan(learned, paired);
        if (paired.contains(USB)) result.add(USB);
        if ("remote".equals(kind(remote))) result.add(remote);
        return result;
    }

    static String label(String host, String route) {
        String expected = kind(host);
        if (!route.isEmpty() && !route.equals(expected)) throw new IllegalArgumentException();
        switch (expected) {
            case "local": return "局域网";
            case "usb": return "USB";
            case "remote": return "远程";
            default: throw new IllegalArgumentException();
        }
    }
}
