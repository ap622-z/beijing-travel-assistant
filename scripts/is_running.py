"""Let the Windows launcher reopen this app when it's already serving locally."""

from http.client import HTTPConnection, HTTPException
from pathlib import Path


def running() -> bool:
    """A Streamlit health check alone could identify an unrelated app."""
    server = HTTPConnection("127.0.0.1", 8501, timeout=1)
    try:
        image = Path(__file__).resolve().parents[1] / "static" / "panorama.jpg"
        server.request("GET", "/app/static/panorama.jpg")
        response = server.getresponse()
        return response.status == 200 and response.read(image.stat().st_size + 1) == image.read_bytes()
    except (OSError, HTTPException):
        return False
    finally:
        server.close()


if __name__ == "__main__":
    if not running():
        raise SystemExit(1)
    import webbrowser

    print("漫游北京已在运行　http://127.0.0.1:8501")
    webbrowser.open("http://127.0.0.1:8501")
