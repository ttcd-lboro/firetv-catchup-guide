# How the Fire TV apps are opened

Android apps can be started with a link that says what to show. These are the formats this project uses, in
`server/catchup/links.py`. They were worked out in December 2026 on a third-generation Fire TV Stick, from what the
Fire TV's Live menu sends and what each app accepts. None of them is documented, so they may stop working.

To try one, turn on ADB debugging on the Fire TV, then:

    adb connect FIRE-TV-IP:5555
    adb shell am start -a android.intent.action.VIEW -d "'my5://watch/C5490220001'"

## A programme that has been on

| App | Package | Link | Opens |
| --- | --- | --- | --- |
| BBC iPlayer | `uk.co.bbc.iplayer` | `https://www.live.bbctvapps.co.uk/tap/iplayer?deeplink=tv/playback/PID` | The episode |
| ITVX | `air.ITVMobilePlayer` | `https://app.10ft.itv.com/amazonfiretv/?ccid=CODE&intent=programme` | The show's page |
| Channel 4 | `com.channel4.ondemand` | `channel4://programmes/SHOW/on-demand/12345-001` | The episode |
| 5 | `com.mobileiq.demand5` | `my5://watch/C5…` | The episode |

- **iPlayer** has to be started by name, with `-n uk.co.bbc.iplayer/uk.co.bbc.MainActivity`.
- **ITVX**: `CODE` is `titleCCId` in the data behind itv.com's TV guide. The app can open a single episode, but it looks
  the ID up with an ITV service that recognised none of the IDs on ITV's site.

## What's on now

| App | How |
| --- | --- |
| BBC iPlayer | As above, with `urn:bbc:iplayer:service:bbc_one/live` in place of the PID |
| ITVX | Start `air.ITVMobilePlayer/.ITVActivity` with the text extra `channelName` = `itv` |
| Channel 4 | `channel4://www.channel4.com/now/C4` |
| 5 | Start `com.channel5.my5.tv.ui.liveplayer.view.LivePlayerActivity` with the text extra `channel_id` = `C5` |

Only the main channels above have been checked. The IDs for the others follow the same pattern.

## If a link stops working

Open the channel from the Fire TV's Live menu, then look at what it sent:

    adb logcat -d | grep TuneService

Please open an issue with what you find, after removing anything personal from the log.
