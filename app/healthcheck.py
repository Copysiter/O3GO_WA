"""Container probe without importing the application or initializing its DB."""
import json
import os
from urllib.request import ProxyHandler, build_opener


def main():
    port = os.environ.get('PROJECT_PORT', '8000')
    # A local probe must not depend on HTTP_PROXY/HTTPS_PROXY settings.
    opener = build_opener(ProxyHandler({}))
    with opener.open(f'http://127.0.0.1:{port}/health/live', timeout=5) as response:
        if response.status != 200:
            raise RuntimeError('Unexpected health status')
        payload = json.load(response)
        if payload.get('service') != 'o3go_wa' or payload.get('status') != 'ok':
            raise RuntimeError('Unexpected health response')


if __name__ == '__main__':
    main()
