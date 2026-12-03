"""Audio capture: devices, sources, segmentation and per-source pipelines.

Adapted from the Interview Assistant's audio capture, segmenter and live
listener (see docs/interview-assistant-analysis.md), rewritten for bounded
memory, device-loss recovery, pause/resume and timestamps.
"""
