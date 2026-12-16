# uefn-bench: lets the bench pick a test, reset the save and take pictures while the game runs. Debug only: the bench puts
# this file and its listener device in for a test run and takes them out again. Nothing here belongs in a published game.
#
# The project supplies, in a file of its own:   BenchResetSave(Player:player):void
# A test device starts with:                    if (not Enabled?): return      (the bench swaps this for BenchPicked)
# A test that shows screens calls:              BenchPicture(GetPlayspace(), "name")
#
# Signals from the bench: one jump resets the save, N + 1 jumps pick test N, a crouch means "picture taken". The listener
# prints how many jumps it heard, because the game can drop a key press and the bench must not trust a wrong count.

using { /Fortnite.com/Characters }
using { /Fortnite.com/Devices }
using { /Fortnite.com/Playspaces }
using { /Verse.org/Simulation }

BenchBurstGap:float = 2.5               # a burst of jumps has ended when this long passes without one
BenchPictureLimit:float = 15.0          # how long a screen is held: pictures took 6 to 10 s live, and an open menu blocks the crouch

bench_listener_device := class(creative_device):
    OnBegin<override>()<suspends>:void =
        BenchCharacter(GetPlayspace())
        Sleep(3.0)                      # let the player land and take control
        Print("BENCH ready")
        loop:
            Jumps := BenchBurst(GetPlayspace())
            Print("BENCH heard {Jumps}")
            if (Jumps = 1, P := GetPlayspace().GetPlayers()[0]):
                BenchResetSave(P)
                Print("BENCH save reset")

# Waits until the first player has a character.
BenchCharacter(Space:fort_playspace)<suspends>:fort_character =
    loop:
        if (P := Space.GetPlayers()[0], C := P.GetFortCharacter[]):
            return C
        Sleep(0.25)

# Waits for a burst of jumps and returns how many there were.
BenchBurst(Space:fort_playspace)<suspends>:int =
    var Jumps:int = 0
    loop:
        C := BenchCharacter(Space)
        Wait := if (Jumps = 0) then 5.0 else BenchBurstGap      # looks again every 5 s: a respawn brings a new character
        Jumped := race:
            block:
                C.JumpedEvent().Await()
                true
            block:
                Sleep(Wait)
                false
        if (Jumped?):
            set Jumps += 1
        else if (Jumps > 0):
            return Jumps

# Waits until the bench picks a test, and says whether it was this one.
BenchPicked(Space:fort_playspace, Number:int)<suspends>:logic =
    loop:
        Jumps := BenchBurst(Space)
        if (Jumps = Number + 1):
            Print("BENCH picked {Number}")
            return true
        if (Jumps > 1):
            return false

# Holds the current screen until the bench has its picture.
BenchPicture(Space:fort_playspace, Name:string)<suspends>:void =
    C := BenchCharacter(Space)
    race:
        block:
            Print("BENCH picture {Name}")
            C.CrouchedEvent().Await()
        Sleep(BenchPictureLimit)
    Print("BENCH carry on")
