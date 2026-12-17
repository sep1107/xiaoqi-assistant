"""Exercise the Android timeline on a host JDK with synthetic chat pages."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "android" / "Timeline.java"
JDK = Path(os.environ.get("JAVA_HOME", "/opt/homebrew/opt/openjdk@17")) / "bin"


class AndroidTimelineTest(unittest.TestCase):
    def test_merge_and_reconnect(self):
        javac = JDK / "javac" if (JDK / "javac").is_file() else shutil.which("javac")
        java = JDK / "java" if (JDK / "java").is_file() else shutil.which("java")
        if not javac or not java:
            self.skipTest("JDK unavailable")
        with tempfile.TemporaryDirectory() as out:
            runner = Path(out) / "CheckTimeline.java"
            runner.write_text(r"""
package io.github.sep1107.s1voice;

import java.util.*;

class CheckTimeline {
    static List<Timeline.Item> page(int first, int last) {
        List<Timeline.Item> items = new ArrayList<>();
        for (int i=first; i<=last; i++)
            items.add(new Timeline.Item("m"+i, i%2==0 ? "assistant" : "user", "收到", i));
        return items;
    }

    static void check(Timeline t, int first, int last, String cursor) {
        assert t.before.equals(cursor) : t.before;
        assert t.rows.size()==last-first+1 : t.rows.size();
        for (int i=first; i<=last; i++)
            assert t.index("m"+i)==i-first : i;
    }

    public static void main(String[] args) {
        Timeline t = new Timeline();
        Timeline.Item previous = t.last();
        assert !t.tailChanged(previous);
        assert t.refresh(page(9,12), "a", true).isEmpty();
        assert t.tailChanged(previous);
        previous = t.last();
        t.older(page(6,9), "b");
        t.older(page(6,9), "b");
        t.older(page(3,6), "c");
        check(t,3,12,"c");
        assert !t.tailChanged(previous);

        // Refresh updates the overlapping tail without losing older scrollback.
        List<Timeline.Item> head = page(11,14);
        head.set(0,new Timeline.Item("m11","user","核对",11));
        head.add(head.get(3));
        assert t.refresh(head,"d",true).isEmpty();
        assert t.tailChanged(previous);
        previous = t.last();
        assert t.refresh(head,"d",true).isEmpty();
        assert !t.tailChanged(previous);
        check(t,3,14,"c");
        assert t.rows.get(8).text.equals("核对");

        // A longer reply can replace the last row without increasing the count.
        head.set(3,new Timeline.Item("m14","assistant","收到，已处理",14));
        assert t.refresh(head,"d",true).isEmpty();
        assert t.tailChanged(previous);
        previous = t.last();

        // Stage a multi-page gap, exposing the new tail only once contiguous.
        assert t.refresh(page(39,48),"e",true).equals("e");
        assert t.refresh(page(30,39),"f",false).equals("f");
        assert t.refresh(page(20,29),"g",false).equals("g");
        check(t,3,14,"c");
        assert !t.tailChanged(previous);
        assert t.refresh(page(11,20),"h",false).isEmpty();
        assert t.tailChanged(previous);
        check(t,3,48,"c");
        t.older(page(1,2),"");
        check(t,1,48,"");

        // A new head supersedes an interrupted reconnect.
        assert t.refresh(page(60,63),"i",true).equals("i");
        assert t.refresh(page(47,52),"j",true).isEmpty();
        check(t,1,52,"");
        t.tag="known";
        assert t.refresh(page(80,85),"k",true).equals("k");
        t.reset();
        assert t.rows.isEmpty() && t.before.isEmpty() && t.tag.isEmpty();
        assert t.refresh(page(1,3),"",false).isEmpty();
        check(t,1,3,"");
        previous = t.last();
        assert t.refresh(page(2,4),"",true).isEmpty();
        assert t.tailChanged(previous);
        check(t,2,4,"");

        // Long gaps stop at 200 staged messages; older ones remain pageable.
        for (int i=0; i<10; i++) {
            String next=t.refresh(page(201-i*20,220-i*20),"p"+i,i==0);
            assert next.equals(i==9 ? "" : "p"+i);
        }
        check(t,21,220,"p9");
        t.older(page(1,20),"");
        check(t,1,220,"");
    }
}
""")
            subprocess.run([javac, "-encoding", "UTF-8", "-d", out, SOURCE, runner], check=True)
            subprocess.run([java, "-ea", "-cp", out, "io.github.sep1107.s1voice.CheckTimeline"], check=True)
