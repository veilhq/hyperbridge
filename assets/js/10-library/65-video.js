  // Videos are decoded here (the webview plays them), sampled into still frames, and sent to Python as one animated webp.
  var VIDEO_FPS = 12;
  var VIDEO_MIN_FPS = 6;
  var VIDEO_MAX_SECONDS = 20;
  var VIDEO_EDGE = 640;
  var VIDEO_PIXEL_BUDGET = 46000000;
  var VIDEO_BATCH = 12;
  var VIDEO_SEEK_MS = 15000;
  var VIDEO_NAME = /\.(mp4|webm|mov|m4v|ogv)(?:[?#]|$)/i;
  var videoQueue = Promise.resolve();

  function isVideoFile(file) {
    return Boolean(file) && ((file.type || "").indexOf("video/") === 0 || VIDEO_NAME.test(file.name || ""));
  }

  function isVideoLink(url) {
    try { return VIDEO_NAME.test(new URL(url).pathname); } catch (err) { return false; }
  }

  // Resolves once the video has an event, rejecting on a load error or after a timeout.
  function videoEvent(video, name) {
    return new Promise(function (resolve, reject) {
      var timer = setTimeout(function () { finish(new Error("The video stopped responding.")); }, VIDEO_SEEK_MS);
      function finish(err) {
        clearTimeout(timer);
        video.removeEventListener(name, onEvent);
        video.removeEventListener("error", onError);
        if (err) reject(err); else resolve();
      }
      function onEvent() { finish(null); }
      function onError() { finish(new Error("The video could not be read.")); }
      video.addEventListener(name, onEvent);
      video.addEventListener("error", onError);
    });
  }

  function seekVideo(video, seconds) {
    var seeked = videoEvent(video, "seeked");
    video.currentTime = seconds;
    return seeked;
  }

  // Picks the frame size and rate that keep the whole clip inside the pixel budget.
  function videoPlan(video) {
    var seconds = isFinite(video.duration) && video.duration > 0 ? Math.min(video.duration, VIDEO_MAX_SECONDS) : VIDEO_MAX_SECONDS;
    var scale = Math.min(1, VIDEO_EDGE / Math.max(video.videoWidth, video.videoHeight));
    var fps = VIDEO_FPS;
    var area = function () { return Math.round(video.videoWidth * scale) * Math.round(video.videoHeight * scale); };
    while (fps > VIDEO_MIN_FPS && area() * fps * seconds > VIDEO_PIXEL_BUDGET) fps -= 1;
    if (area() * fps * seconds > VIDEO_PIXEL_BUDGET) scale *= Math.sqrt(VIDEO_PIXEL_BUDGET / (area() * fps * seconds));
    return {
      width: Math.max(1, Math.round(video.videoWidth * scale)),
      height: Math.max(1, Math.round(video.videoHeight * scale)),
      count: Math.max(1, Math.floor(seconds * fps)),
      fps: fps,
    };
  }

  // Decodes a video source into frames, sending them to the open clip in batches; resolves to the frame durations.
  function sampleVideo(clipId, src) {
    var bridge = api();
    var video = document.createElement("video");
    video.muted = true;
    video.preload = "auto";
    video.playsInline = true;
    var loaded = videoEvent(video, "loadeddata");
    video.src = src;
    return loaded.then(function () {
      if (!video.videoWidth || !video.videoHeight) throw new Error("That file has no picture.");
      var plan = videoPlan(video);
      var canvas = document.createElement("canvas");
      canvas.width = plan.width;
      canvas.height = plan.height;
      var context = canvas.getContext("2d");
      var durations = [];
      var batch = [];
      var flush = function () {
        var frames = batch;
        batch = [];
        if (!frames.length) return Promise.resolve();
        return Promise.resolve(bridge.add_video_frames(clipId, frames)).then(function (result) {
          if (!result || !result.ok) throw new Error(result && result.error ? result.error : "Could not save that video.");
        });
      };
      var step = function (index) {
        if (index >= plan.count) return flush();
        return seekVideo(video, index / plan.fps).then(function () {
          context.drawImage(video, 0, 0, plan.width, plan.height);
          batch.push(canvas.toDataURL("image/jpeg", 0.92));
          durations.push(Math.round((index + 1) * 1000 / plan.fps) - Math.round(index * 1000 / plan.fps));
          return batch.length >= VIDEO_BATCH ? flush() : null;
        }).then(function () { return step(index + 1); });
      };
      return step(0).then(function () { return durations; });
    }).then(function (durations) {
      video.removeAttribute("src");
      video.load();
      return durations;
    }, function (err) {
      video.removeAttribute("src");
      video.load();
      throw err;
    });
  }

  // Runs one clip end to end: sample, encode, then refresh the library; any failure closes the clip.
  function saveClip(clipId, src) {
    var bridge = api();
    return sampleVideo(clipId, src).then(function (durations) {
      return Promise.resolve(bridge.finish_video(clipId, durations));
    }).then(function (result) {
      if (!result || !result.ok) throw new Error(result && result.error ? result.error : "Could not save that video.");
      toast("success", "Added video.");
      load(true);
      refreshStats();
    }).catch(function (err) {
      if (bridge.cancel_video) bridge.cancel_video(clipId);
      toast("error", err && err.message ? err.message : "Could not save that video.");
    });
  }

  function queueVideo(task) {
    videoQueue = videoQueue.then(task, task);
    return videoQueue;
  }

  // A dropped or pasted video file plays from a local object URL.
  function addVideoFile(file) {
    var bridge = api();
    if (!bridge || !bridge.begin_video) return;
    queueVideo(function () {
      toast("info", "Saving video...");
      return Promise.resolve(bridge.begin_video(file.name || "")).then(function (opened) {
        var src = URL.createObjectURL(file);
        return saveClip(opened.clip_id, src).then(function () { URL.revokeObjectURL(src); });
      });
    });
  }

  // A video link is downloaded by Python, then read back from the loopback server as a local object URL.
  function addVideoLink(url) {
    var bridge = api();
    if (!bridge || !bridge.fetch_video) return;
    queueVideo(function () {
      toast("info", "Downloading video...");
      return Promise.resolve(bridge.fetch_video(url)).then(function (opened) {
        if (!opened || !opened.ok) {
          toast("error", opened && opened.error ? opened.error : "Could not download that video.");
          return null;
        }
        return fetch(opened.url).then(function (reply) {
          if (!reply.ok) throw new Error("Could not open that video.");
          return reply.blob();
        }).then(function (blob) {
          var src = URL.createObjectURL(blob);
          return saveClip(opened.clip_id, src).then(function () { URL.revokeObjectURL(src); });
        }).catch(function (err) {
          bridge.cancel_video(opened.clip_id);
          toast("error", err && err.message ? err.message : "Could not open that video.");
        });
      });
    });
  }

  // Video files dropped on the library are decoded here; Python's drop handler leaves them alone.
  function onVideoDrop(event) {
    var files = event.dataTransfer ? Array.prototype.slice.call(event.dataTransfer.files || []) : [];
    files.filter(isVideoFile).forEach(addVideoFile);
  }
