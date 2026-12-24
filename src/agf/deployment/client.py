"""Fixed local project adapter for the generic deployment worker.

The command comes from trusted operator configuration, never webhook content.
This module does not grant privileges or install an executor on the host.
"""
import json
import os
import subprocess

from agf.deployment.state import _request


class ProjectExecutor:
    def __init__(self, command, *, timeout=120):
        if (not isinstance(command, tuple) or not command or any(not isinstance(x, str) or not x for x in command)
                or not os.path.isabs(command[0]) or type(timeout) is not int or not 1 <= timeout <= 3600):
            raise ValueError('Invalid fixed executor configuration')
        self.command = command
        self.timeout = timeout

    def _call(self, action, request):
        normalized = json.loads(_request(request))
        return self._exchange({'action': action, 'request': normalized}, read_only=action != 'deploy')

    def _exchange(self, envelope, *, read_only):
        payload = json.dumps(envelope, separators=(',', ':')).encode('utf-8')
        result = subprocess.run(self.command, input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=min(self.timeout, 15) if read_only else self.timeout,
                                check=True, env={'PATH': os.defpath})
        if len(result.stdout) > 8192:
            raise ValueError('Oversized executor response')
        response = json.loads(result.stdout.decode('utf-8'))
        if not isinstance(response, dict):
            raise ValueError('Invalid executor response')
        return response

    def __call__(self, request):
        return self._call('deploy', request)

    def status(self, request):
        return self._call('status', request)

    def retry_status(self, request):
        return self._call('retry-status', request)

    def operator_retry_proof(self, request):
        return self._call('operator-retry-proof', request)

    def operator_retry_deploy(self, request, proof):
        return self._exchange({'action': 'operator-retry-deploy', 'request': json.loads(_request(request)),
                               'proof': proof}, read_only=False)
