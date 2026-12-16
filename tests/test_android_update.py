"""Host-side checks of the exact Java validation used on the S1."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


class UpdatePackageTest(unittest.TestCase):
    def test_version_digest_size_package_signature_and_rollback(self):
        jdk = Path(os.environ.get("JAVA_HOME", "/opt/homebrew/opt/openjdk@17")) / "bin"
        javac, java = [jdk / x if (jdk / x).is_file() else shutil.which(x) for x in ("javac", "java")]
        if not javac or not java:
            self.skipTest("JDK unavailable")
        with tempfile.TemporaryDirectory() as out:
            source = Path(__file__).resolve().parents[1] / "android/UpdatePackage.java"
            runner = Path(out) / "Check.java"
            runner.write_text(r"""
package io.github.sep1107.s1voice;

class Check {
    static final String hash="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
    static void reject(Runnable op) {
        try { op.run(); throw new AssertionError(); } catch(IllegalArgumentException expected) {}
    }
    public static void main(String[] args) throws Exception {
        reject(() -> new UpdatePackage("1.0",3,hash));
        reject(() -> new UpdatePackage("1.0.0-beta",3,hash));
        reject(() -> new UpdatePackage("1.0.0",0,hash));
        reject(() -> new UpdatePackage("1.0.0",8388609,hash));
        reject(() -> new UpdatePackage("1.0.0",3,"bad"));
        UpdatePackage next=new UpdatePackage("0.10.0",3,hash);
        assert next.newer("0.9.9") && !next.newer("0.10.0") && !next.newer("1.0.0");
        next.append(new byte[]{97});
        assert !next.intact();
        next.append(new byte[]{98,99});
        assert next.intact();
        reject(() -> next.append(new byte[]{0}));
        next.bytes[2]=0;
        assert !next.intact();
        Object[] sig={"publisher"};
        assert next.matches("pkg","pkg","0.10.0",10,11,sig,sig.clone());
        assert !next.matches("pkg","other","0.10.0",10,11,sig,sig);
        assert !next.matches("pkg","pkg","0.10.1",10,11,sig,sig);
        assert !next.matches("pkg","pkg","0.10.0",10,9,sig,sig);
        assert !next.matches("pkg","pkg","0.10.0",10,10,sig,sig);
        assert !next.matches("pkg","pkg","0.10.0",10,11,sig,new Object[]{"unknown"});
        assert !next.matches("pkg","pkg","0.10.0",10,11,null,null);
    }
}
""")
            subprocess.run([javac, "-encoding", "UTF-8", "-d", out, source, runner], check=True)
            subprocess.run([java, "-ea", "-cp", out, "io.github.sep1107.s1voice.Check"], check=True)
