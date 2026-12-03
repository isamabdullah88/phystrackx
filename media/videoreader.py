"""
video_reader.py

A lightweight OpenCV-based video reader class.

Author: Isam Balghari
"""

from math import floor
from typing import Optional
import logging
import cv2
import numpy as np
from numpy.typing import NDArray


class VideoReader:
    """
    A simple wrapper for OpenCV's VideoCapture using the FFmpeg backend.
    Provides basic methods for frame reading and seeking.
    """

    def __init__(self, videopath: str, threads: Optional[int] = None) -> None:
        """
        Initialize the video reader.

        Args:
            videopath: Path to the video file.
            threads: The most threads the decoder may use (None: its own choice).
        """
        options = [] if threads is None else [cv2.CAP_PROP_N_THREADS, int(threads)]
        self._reader = cv2.VideoCapture(videopath, cv2.CAP_FFMPEG, options)
        self._idx = 0
        self._start_idx = 0
        self._next: Optional[int] = 0  # Frame the next plain read returns (None if unknown)

        if not self._reader.isOpened():
            raise IOError(f"Unable to open video: {videopath}")

        self.fcount: int = floor(self._reader.get(cv2.CAP_PROP_FRAME_COUNT))
        self.width: int = floor(self._reader.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height: int = floor(self._reader.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self.fps: int = floor(self._reader.get(cv2.CAP_PROP_FPS))

        self.logger = logging.getLogger(self.__class__.__name__)
        self.logger.info(f"VideoReader initialized at: {videopath}.")
        self.logger.info(f"Video properties: {self.fcount} frames, {self.width}x{self.height}, {self.fps} fps.")

    def read(self, index: Optional[int] = None) -> NDArray[np.uint8]:
        """
        Read a single frame from the video.

        Args:
            index: Optional frame index to seek before reading.

        Returns:
            The read frame as a NumPy array, or None if reading fails.
        """
        if index is not None:
            # Seeking decodes from the previous keyframe, which costs tens of frames; stepping to
            # the next frame does not need it
            if index != self._next:
                self.seek(index)
            self._idx = index
        else:
            self._idx += 1

        ret, frame = self._reader.read()
        self._next = self._next + 1 if ret and self._next is not None else None

        if not ret:
            self.logger.warning("Sending blank frame!")
            return np.zeros((self.height, self.width, 3), np.uint8)

        return frame

    def seek(self, index: int) -> None:
        """
        Seek to a specific frame index.

        Args:
            index: Frame number to seek to.
        """
        self._reader.set(cv2.CAP_PROP_POS_FRAMES, index)
        self._next = index
        self.logger.debug(f"Seeked to frame {index}.")

    def release(self) -> None:
        """
        Release the video capture object.
        """
        self._reader.release()
        self.logger.info("VideoReader released.")
