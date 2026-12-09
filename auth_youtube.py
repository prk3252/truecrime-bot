"""Run ONCE on your own computer: python auth_youtube.py
Opens a browser, you sign in to the Google account that owns your channel,
and it saves token.json (keep it secret, never commit it)."""
from google_auth_oauthlib.flow import InstalledAppFlow

flow = InstalledAppFlow.from_client_secrets_file(
    "client_secret.json", ["https://www.googleapis.com/auth/youtube.upload"])
creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
open("token.json", "w").write(creds.to_json())
print("Saved token.json")
