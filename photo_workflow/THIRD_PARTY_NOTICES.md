# Local recognition models

Photo Desk uses OpenCV Zoo models pinned to repository commit
`48b10fa505aeb51fbd127fc60a5c660040e823b7`:

- YuNet `face_detection_yunet_2023mar.onnx`, MIT licence.
  Copyright (c) 2020 Shiqi Yu <shiqi.yu@gmail.com>.
- SFace `face_recognition_sface_2021dec.onnx`, Apache License 2.0.

Source: https://github.com/opencv/opencv_zoo

The unmodified licence files are downloaded, checksum-verified and retained in
`/opt/ave-models/YuNet-LICENSE.txt` and `/opt/ave-models/SFace-LICENSE.txt` in the
Docker image alongside the models. Model downloads happen during the build;
face processing runs locally and uses no recognition API.
