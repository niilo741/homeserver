# Health

A private dashboard for Garmin data, with older Apple Watch history. Python standard library only. Running on Raspberry Pi.

## Set up

1. Create a key in Garmin Connect: https://connect.garmin.com/app/settings/personalApiToken
2. Copy it, then save it from this folder:

   ```bash
   (umask 077; pbpaste > data/garmin_key.txt)
   ```

3. Start the dashboard, open http://localhost:8321 and press **Sync now**:

   ```bash
   python3 server.py
   ```

4. Import Apple Watch history once. On the iPhone: Health, profile picture, Export All Health Data.

   ```bash
   python3 apple_health.py ~/Downloads/export.zip
   ```

The Garmin key expires after at most one year. Garmin emails a reminder; replace the file then.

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
