// SPDX-License-Identifier: GPL-3.0-only
import 'dart:convert';
import 'dart:io';
import 'dart:ui';

import 'package:flutter/scheduler.dart';

/// Local opt-in only. Never log search terms, application IDs or file paths.
class Profile {
  final bool enabled = Platform.environment['GOFR_PROFILE'] == '1';
  final _elapsed = Stopwatch()..start();

  void mark(String name, [Map<String, Object?> fields = const {}]) {
    if (!enabled) return;
    stdout.writeln(
      jsonEncode({
        'event': name,
        'us': _elapsed.elapsedMicroseconds,
        'frame_id': PlatformDispatcher.instance.frameData.frameNumber,
        ...fields,
      }),
    );
  }

  void afterFrame(String name, [Map<String, Object?> fields = const {}]) {
    if (!enabled) return;
    SchedulerBinding.instance.addPostFrameCallback((_) => mark(name, fields));
  }

  void watchFrames() {
    if (!enabled) return;
    SchedulerBinding.instance.addTimingsCallback((List<FrameTiming> timings) {
      for (final frame in timings) {
        mark('frame', {
          'frame_id': frame.frameNumber,
          'build_us': frame.buildDuration.inMicroseconds,
          'raster_us': frame.rasterDuration.inMicroseconds,
          'total_us': frame.totalSpan.inMicroseconds,
          'vsync_us': frame.timestampInMicroseconds(FramePhase.vsyncStart),
        });
      }
    });
  }
}
