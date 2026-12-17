"""Device doubles for testing the Python API without a transport."""

import json
from collections import deque

import omnibci as o


class FakeDevice:
    def __init__(self, *events):
        self.events = deque(events)
        self.calls = []
        self.close_error = None

    def read(self, timeout):
        self.calls.append(("read", timeout))
        event = (
            self.events.popleft() if self.events else o.DeviceTimeoutError("timeout")
        )
        if isinstance(event, Exception):
            raise event
        return event

    def start(self, timeout):
        self.calls.append(("start", timeout))

    def stop(self, timeout):
        self.calls.append(("stop", timeout))

    def close(self, timeout):
        self.calls.append(("close", timeout))
        if self.close_error:
            raise self.close_error

    def configure(self, config, timeout):
        self.calls.append(("configure", json.loads(config)))

    def snapshot_json(self):
        return json.dumps(
            dict(
                state="ready",
                metadata=dict(firmware="1", hardware="ADS1299", protocol="1"),
                config=dict(o.FrontendConfig()._wire(), verified=True),
                generation=1,
                samples=0,
                missing_samples=0,
                crc_errors=0,
                ble={},
                error=None,
            )
        )


class ImpedanceDevice:
    def __init__(
        self,
        *,
        state="streaming",
        config,
        batches=(),
        start_failures=(),
        stop_failures=(),
        configure_failures=(),
        read_error=None,
    ):
        self.state = state
        self.config = None if config is None else dict(config._wire(), verified=True)
        self.batches = deque(batches)
        self.start_failures = deque(start_failures)
        self.stop_failures = deque(stop_failures)
        self.configure_failures = deque(configure_failures)
        self.read_error = read_error
        self.generation = 0
        self.calls = []

    @staticmethod
    def _failure(failures):
        return failures.popleft() if failures else None

    def configure(self, config, timeout):
        parsed = json.loads(config)
        self.calls.append(("configure", parsed))
        failure = self._failure(self.configure_failures)
        if failure is not None:
            raise failure
        self._apply_config(parsed)

    def _apply_config(self, parsed):
        self.config = dict(parsed, verified=True)

    def start(self, timeout):
        self.calls.append(("start", None))
        failure = self._failure(self.start_failures)
        if failure is not None:
            raise failure
        self.state = "streaming"
        self.generation += 1

    def stop(self, timeout):
        self.calls.append(("stop", None))
        failure = self._failure(self.stop_failures)
        if failure is not None:
            self.state = "faulted"
            raise failure
        self.state = "ready"

    def read(self, timeout):
        self.calls.append(("read", timeout))
        if self.read_error is not None:
            raise self.read_error
        if self.batches:
            return self.batches.popleft()
        raise o.DeviceTimeoutError("no samples")

    def close(self, timeout):
        self.calls.append(("close", None))

    def snapshot_json(self):
        return json.dumps(
            dict(
                state=self.state,
                metadata=self.metadata,
                config=self.config,
                generation=self.generation,
                samples=0,
                missing_samples=0,
                crc_errors=0,
                ble={},
                error=None,
            )
        )


def control_calls(fake):
    return [name for name, _ in fake.calls]


def configure_calls(fake):
    return [value for name, value in fake.calls if name == "configure"]
