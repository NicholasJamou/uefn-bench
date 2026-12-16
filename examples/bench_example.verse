# The smallest test uefn-bench can run. Copy it into your project's Verse folder; `uefn-bench init` will find it.
# It stays off in your game: the bench switches it on by swapping the guard below, and only while it is testing.

using { /Fortnite.com/Devices }
using { /Verse.org/Simulation }

bench_example_device := class(creative_device):
    @editable Enabled:logic = false

    OnBegin<override>()<suspends>:void =
        if (not Enabled?):
            return
        Players := GetPlayspace().GetPlayers()
        Print("EXAMPLE players: {Players.Length}")
        Print("EXAMPLE end")
