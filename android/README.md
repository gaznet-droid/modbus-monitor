# ModPi Energy for Android

A small Home Screen widget for Android that shows the same figures as the ModPi iPhone widget:
Solar now with the Charging line, Import, House and Battery volts with the charge bar, and
Solar, Import and Export today.

A second widget, Home Energy Consumption, shows the energy the house used over the last 7 days (today
included): the total and one bar a day. It reads `/api/widget/week`, worked out from the same pasted
address. House energy is grid import less export plus the three inverters. A day with gaps shows a
dash and is left out of the total, and the widget then says how many days it counted.

A third widget, 7 Days Consumption, shows the same figures in another layout: the total in the title,
full-width bars, and each day's kWh under its date.

It reads the public, read-only `/api/widget` summary (see `router/widget.py` for the exact
fields). No libraries, no sign-in, no account.

## Install on a phone

The easy way: sign in to ModPi and open the menu, then Android widget. The page has a download button and the steps. The file it serves is `router/web/downloads/ModPi-Energy.apk`; copy a newly built APK there (and to `dist/`) to update it.

By hand:

1. Copy `dist/ModPi-Energy.apk` to the phone (AirDrop does not work for Android; use Drive,
   email to yourself, or a USB cable).
2. Open it on the phone. Android asks once to allow installs from that app (Files, Drive or
   Chrome). Allow it.
3. Open ModPi Energy. Paste the widget address (the full `https://.../api/widget` address,
   or just the site address). Tap Save and test. A preview should appear.
4. Touch and hold an empty space on the Home Screen, tap Widgets, find ModPi Energy and drag
   it onto the screen. Tap the widget to refresh it.

## Notes

- The address is typed into the app and kept only on the phone. It is not in this repo, the
  APK or the logs. Only `https` addresses are accepted.
- Android limits how often widgets refresh. This one asks about every 15 minutes and Android
  may stretch that when the phone is idle. Tap the widget for a fresh reading.
- If a refresh fails the last reading stays on screen, marked "offline" or "x min ago". A
  missing figure shows a dash, never a guess.
- The APK is signed with the standard debug key, which is fine for installing by hand. To
  update, install a newer APK over the old one built on this same Mac.

## Build

Needs Java 17, Gradle and the Android SDK (platform 34). On the Mac these are installed with
Homebrew (`openjdk@17`, `gradle`, `android-commandlinetools`).

```
cd android
export JAVA_HOME=/opt/homebrew/opt/openjdk@17
export ANDROID_HOME=/opt/homebrew/share/android-commandlinetools
echo "sdk.dir=$ANDROID_HOME" > local.properties
./gradlew assembleDebug
cp app/build/outputs/apk/debug/app-debug.apk dist/ModPi-Energy.apk
```

`local.properties`, build output and `*.apk` are git-ignored, so the APK is not committed.
