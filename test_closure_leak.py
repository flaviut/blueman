#!/usr/bin/env python3
"""
Microbenchmark to expose closure leak difference between register_object (old)
and register_object_with_closures2 (new).

Unlike test_register_leak.py, this:
  - Runs a real GLib main loop in a background thread
  - Makes an actual D-Bus method call each cycle so closures get invoked
  - Tracks refcount of the bound method passed as closure

Usage:
    python test_closure_leak.py [old|new] [iterations]

    old         - force register_object (old API, potential leak)
    new         - force register_object_with_closures2 (default)
    iterations  - number of cycles (default: 2000)
"""
import gc
import sys
import threading
import time
from datetime import datetime

from gi.repository import GLib, Gio

from blueman.main.DbusService import DbusService


def rss_kb() -> int:
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    raise RuntimeError("VmRSS not found")


class LeakTestService(DbusService):
    def __init__(self, use_old_api: bool) -> None:
        super().__init__(None, "org.blueman.test.LeakTest", "/org/blueman/test/LeakTest", Gio.BusType.SESSION)
        self.add_method("Ping", (), "s", self._ping)
        self._use_old_api = use_old_api

    def _ping(self) -> str:
        return "pong"

    def register(self) -> None:
        super().register(force_old_api=self._use_old_api)


def main() -> None:
    api = sys.argv[1] if len(sys.argv) > 1 else "new"
    iterations = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
    use_old_api = api == "old"

    print(f"API: {'register_object (old)' if use_old_api else 'register_object_with_closures2 (new)'}")
    print(f"Cycles: {iterations}")

    # Start a real GLib main loop in a background thread
    loop = GLib.MainLoop()
    loop_thread = threading.Thread(target=loop.run, daemon=True)
    loop_thread.start()

    svc = LeakTestService(use_old_api)
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    own_name = bus.get_unique_name()

    filename = f"closure_leak_{api}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    print(f"Writing to {filename}\n")

    with open(filename, "w") as csv:
        csv.write("cycle,rss_kb,handler_refcount\n")

        t_batch = time.monotonic()
        try:
            for i in range(1, iterations + 1):
                svc.register()

                # Actually invoke the method so the closure fires
                bus.call_sync(
                    own_name,
                    "/org/blueman/test/LeakTest",
                    "org.blueman.test.LeakTest",
                    "Ping",
                    GLib.Variant("()", ()),
                    None,
                    Gio.DBusCallFlags.NONE,
                    -1,
                    None,
                )

                svc.unregister()

                gc.collect()
                rss = rss_kb()
                # sys.getrefcount adds 1 for the getrefcount call itself
                refcount = sys.getrefcount(svc._ping) - 1
                csv.write(f"{i},{rss},{refcount}\n")
                csv.flush()

                if i % 100 == 0:
                    elapsed = time.monotonic() - t_batch
                    print(f"  cycle {i:>6}  RSS: {rss} KB  handler refs: {refcount}  ({elapsed*1000:.0f}ms/100 iters)")
                    t_batch = time.monotonic()

        except KeyboardInterrupt:
            print(f"\nStopped at cycle {i}")

    loop.quit()
    print("Done.")


if __name__ == "__main__":
    main()
