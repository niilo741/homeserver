# Health

A private dashboard for Garmin data, with older Apple Watch history. Python standard library only. Running on Raspberry Pi.

## Set up on the Raspberry Pi

1. Get the code:

   ```bash
   git clone https://github.com/niilo741/homeserver.git ~/homeserver
   cd ~/homeserver
   ```

2. Create a key in Garmin Connect: https://connect.garmin.com/app/settings/personalApiToken
   Run this, paste the key and press Enter:

   ```bash
   (umask 077; mkdir -p data; read -rsp "Key: " K; echo "$K" > data/garmin_key.txt)
   ```

3. Install [Tailscale](https://tailscale.com/download/linux) on the Pi and the phone, signed in to the same account.

4. Run the dashboard as a systemd service named `health`, with this command:

   ```bash
   /usr/bin/python3 server.py --public-host <pi-name>.<tailnet>.ts.net
   ```

5. Share it inside the tailnet, then open `https://<pi-name>.<tailnet>.ts.net` and press **Sync now**:

   ```bash
   sudo tailscale serve --bg 8321
   ```

   Do not use `tailscale funnel`: the dashboard has no login.

6. Optional: copy an Apple Health export to the Pi and import it once:

   ```bash
   python3 apple_health.py ~/export.zip
   ```


## How it works

- `garmin.py` fetches the last 90 days on the first sync, then everything since the last complete sync plus 7 days.
- `apple_health.py` replaces any earlier import. Records Garmin Connect wrote into Apple Health are skipped.
- `db.py` stores both sources side by side. Garmin wins on days both have.
- The usual range is the mean ± 1 standard deviation of the 28 days before the reading, shown once there are 14.
- The training verdict counts today's signals on the bad side of their usual range: none is "Go hard", one is "Go steady", two or more is "Go easy". It needs three readings from today.
- From the first Garmin day on, workouts from Apple Health are ignored, since they would be copies.
- Pace graphs leave out sessions slower than 12 min/km.
- Garmin's original responses are kept in the `raw` table for future graphs.

Everything personal is in `data/`, which git ignores. The server only answers on this computer.

## Tests

```bash
python3 -m unittest
```
