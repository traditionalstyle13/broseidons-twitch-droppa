"""Windows pop-up notifications, via the PowerShell that ships with Windows."""
import base64
import subprocess
import sys
from xml.sax.saxutils import escape

# Windows only shows toasts from registered apps; PowerShell's app ID always is.
APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"

SCRIPT = """
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml(@'
<toast><visual><binding template="ToastGeneric"><text>{title}</text><text>{body}</text></binding></visual></toast>
'@)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app_id}').Show(
    [Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def notify(title, body):
    if sys.platform != "win32":
        return
    script = SCRIPT.format(title=escape(title), body=escape(body), app_id=APP_ID)
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError:
        pass  # a missing pop-up shouldn't stop the farming
