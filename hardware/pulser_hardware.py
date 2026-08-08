# -*- coding: utf-8 -*-
"""Swabian Instruments Pulse Streamer 8/2 sequence helper.

Channels are described as ``(channel, [start_ns, ...], [width_ns, ...])``
tuples: pulse start times and widths within one repeated period. The sequence
streams indefinitely until :meth:`PS_hardware.stop_output` is called.
"""
from pulsestreamer import PulseStreamer
from pulsestreamer import TriggerStart, TriggerRearm, ClockSource
from pulsestreamer import Sequence


class PS_hardware:
    def __init__(self):
        self.pulser = None
        self.seq = None
        self.n_runs = 'INFINITE'

    def connect(self, IP, value, trigger_mode, clock_mode):
        """Connect (``value=1``) or reset (``value=0``) the Pulse Streamer.

        ``trigger_mode``: ``"Internal"`` starts immediately;
        ``"extra rising edge"`` waits for a hardware rising edge.
        ``clock_mode``: ``"EXT"`` selects the external 10 MHz clock input,
        anything else the internal clock.
        """
        if value == 1:
            self.pulser = PulseStreamer(IP)
            self.n_runs = 'INFINITE'
            rearm = TriggerRearm.MANUAL
            if trigger_mode == "Internal":
                start = TriggerStart.IMMEDIATE
                self.pulser.setTrigger(start=start, rearm=rearm)
            elif trigger_mode == "extra rising edge":
                start = TriggerStart.HARDWARE_RISING
                self.pulser.setTrigger(start=start, rearm=rearm)

            if clock_mode == "EXT":
                self.pulser.selectClock(ClockSource.EXT_10MHZ)
            else:
                self.pulser.selectClock(ClockSource.INTERNAL)
        if value == 0 and self.pulser is not None:
            self.pulser.reset()

    def update_seq(self, Channels, duration):
        """Build and stream one repeated period of the given channels."""
        self.seq = self.PS_channel_seq(Channels, duration)
        self.pulser.stream(self.seq)

    def stop_output(self):
        """Reset the device outputs and restore the immediate trigger."""
        if self.pulser is not None:
            self.pulser.reset()
            start = TriggerStart.IMMEDIATE
            rearm = TriggerRearm.MANUAL
            self.pulser.setTrigger(start=start, rearm=rearm)

    def PS_channel_seq(self, Channels, duration):
        """Convert ``(channel, starts, widths)`` tuples into a Sequence."""
        seq = Sequence()
        for i in range(len(Channels)):
            ch = Channels[i][0]
            ch_seq = [Channels[i][1], Channels[i][2]]
            seq.setDigital(ch, self.PS_seq_transform(ch_seq, duration))
        return seq

    @staticmethod
    def PS_seq_transform(ch_seq, duration):
        """Expand start/width lists into (duration, level) run-length pairs."""
        if ch_seq[0][0] != 0:
            seq_ref = [(ch_seq[0][0], 0), (ch_seq[1][0], 1)]
        else:
            seq_ref = [(ch_seq[1][0], 1)]
        length = len(ch_seq[0])
        for i in range(length - 1):
            middle = [(ch_seq[0][i + 1] - ch_seq[0][i] - ch_seq[1][i], 0), (ch_seq[1][i + 1], 1)]
            seq_ref = seq_ref + middle
        if ch_seq[0][-1] + ch_seq[1][-1] < duration:
            seq_ref = seq_ref + [(duration - ch_seq[0][-1] - ch_seq[1][-1], 0)]
        seq_ref = seq_ref + [(0, 0)]
        return seq_ref
