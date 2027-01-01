"""Supervise the native ingress in the PostgreSQL integration profile."""
import json
import subprocess
import threading


class NativeIngress:
    def __init__(self, binary, store, key_path, port, registry):
        env = dict(store.environment, AGF_TEST_WEBHOOK_KEY_PATH=str(key_path),
                   AGF_TEST_WEBHOOK_PORT=str(port), AGF_TEST_WEBHOOK_REGISTRY=json.dumps(sorted(registry)))
        self.process = subprocess.Popen([str(binary), "issue-ingress-v1"], env=env, cwd="/",
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        text=True, encoding="utf-8")
        self.signal = threading.Condition()
        self.pending = False

    def serve_forever(self):
        for line in self.process.stdout:
            if line == "wake\n":
                with self.signal:
                    self.pending = True
                    self.signal.notify()
            elif line != "ready\n":
                self.shutdown()
                break

    def wait(self, seconds):
        with self.signal:
            self.signal.wait_for(lambda: self.pending, timeout=seconds)
            self.pending = False

    def shutdown(self):
        if self.process.poll() is None:
            try:
                self.process.terminate()
            except ProcessLookupError:
                pass

    def server_close(self):
        self.shutdown()
        try:
            self.process.wait(timeout=45)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        finally:
            self.process.stdout.close()