package io.github.sep1107.s1voice;

import java.security.MessageDigest;
import java.util.Arrays;

final class UpdatePackage {
    final String version;
    final byte[] bytes;
    private final String hash;
    private int used;

    UpdatePackage(String version, int size, String hash) {
        parts(version);
        if (size<=0 || size>8*1024*1024 || !hash.matches("[a-f0-9]{64}"))
            throw new IllegalArgumentException();
        this.version=version;
        this.hash=hash;
        this.bytes=new byte[size];
    }

    private static int[] parts(String version) {
        if (!version.matches("[0-9]{1,8}(\\.[0-9]{1,8}){2}")) throw new IllegalArgumentException();
        String[] parts=version.split("\\.");
        return new int[]{Integer.parseInt(parts[0]),Integer.parseInt(parts[1]),Integer.parseInt(parts[2])};
    }

    boolean newer(String current) {
        int[] next=parts(version), now=parts(current);
        for (int i=0;i<3;i++) if (next[i]!=now[i]) return next[i]>now[i];
        return false;
    }

    void append(byte[] chunk) {
        if (chunk.length==0 || chunk.length>12288 || chunk.length>bytes.length-used)
            throw new IllegalArgumentException();
        System.arraycopy(chunk,0,bytes,used,chunk.length);
        used+=chunk.length;
    }

    boolean matches(String pkg, String target, String name, int oldCode, int newCode,
                    Object[] installed, Object[] downloaded) {
        return pkg.equals(target) && version.equals(name) && newCode>oldCode &&
                installed!=null && installed.length>0 && Arrays.equals(installed,downloaded);
    }

    boolean intact() throws java.security.NoSuchAlgorithmException {
        if (used!=bytes.length) return false;
        StringBuilder actual=new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(bytes))
            actual.append(Integer.toHexString((b&255)|256).substring(1));
        return hash.contentEquals(actual);
    }
}
