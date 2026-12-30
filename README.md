<p align="center"><img src="logo/vt3d-512.png" width="120" alt="Vt3D logo"></p>

# Vt3D (Video to 3D)

Film an object with an Android phone and get a clean low-poly 3D model back. The app uploads the video by itself, a Jetson Nano turns it into a textured GLB, and the model opens in the app, where it can be turned around and shared.

## Using the app

1. Install `vt3d.apk` from the [releases](../../releases). Android 8.0 or later. There is no account and nothing to set up.
2. Put the object on a table with some room around it and good light.
3. Walk around it slowly, two loops, keeping the whole object in view. The app shows how far you are.
4. Leave the rest to the app. Uploads wait for WiFi unless mobile data is allowed in the settings.

A printed mat from [`mat/`](mat) is optional. With one of them under the object the app also shows its real size and volume; without a mat you only get the shape. With the mat you can also hold the phone still and turn the mat with the object on it. Print it at 100% and lay it completely flat. `vt3d-alas-a4-potong-dua.pdf` holds two A4 mats on one A3 sheet, to be cut in half. The volume is that of the outer shape, so a cup counts as if it were full. Film the first loop low, almost level with the object, or a flat top comes out a little too tall.

What it does not do well: transparent, mirror-like or very thin objects; hollows (a cup comes out solid); the side the object stands on.

## How it works

| Folder | Part |
|---|---|
| `android/` | Kotlin app: guided recording, resumable upload, 3D viewer |
| `server/` | HTTPS job server and the worker that feeds the pipeline, Python standard library only |
| `pipeline/` | Video to `model.glb` and `metrics.json` |
| `mat/` | Printable tracking mats and their generator |

The pipeline picks sharp frames, finds the camera positions (COLMAP, or the tags on the mat), cuts the object out of every frame (IS-Net), carves a solid shape from the outlines, then simplifies it and bakes the texture. There are three presets: `fast`, `preview` and `detail`. On a Jetson Nano 4 GB a preview took 8 and 11 minutes for two test videos, and about 4 minutes on a mat. `fast` takes about half as long: 5 minutes 20 seconds instead of 11 minutes, and under 2 minutes on a mat.

Phones register themselves on first start. Guests have daily limits, set at the top of `server/server.py`. `server/invite.py list` and `revoke` manage them.

## Run your own server

You need Docker, Python 3 and OpenSSL. The commands start in the root of the repository.

1. Create the keys. This prints the lines for `android/local.properties`, including your private owner token:

   ```sh
   python3 server/setup.py --url https://ADDRESS:8443
   ```

   Add `--vpn-url https://PUBLIC-ADDRESS:8443` if the server is also reachable from outside, for example through Tailscale Funnel in raw TCP mode. The app checks the certificate fingerprint, so TLS must end at this server.

2. Start the server:

   ```sh
   server/run-jetson.sh
   ```

3. Put `isnet-general-use.onnx` in `.cache/models/` and build the pipeline. The build checks the file's hash:

   ```sh
   docker build -t vt3d-pipeline -f pipeline/Dockerfile .
   pipeline/run.sh --type video --input object.mp4 --out result --preset preview
   ```

4. Run `server/worker.py` as a service. `server/vt3d-worker-laptop.service` uses Docker. `server/vt3d-worker-jetson.service` runs `pipeline/run-jetson.sh` without Docker, inside bubblewrap, and uses the GPU through TensorRT; `pipeline/gpu_segment.cpp` lists the build steps.

## Build the app

JDK 17 and the Android SDK (platform 35) are required.

```sh
cd android
./gradlew :app:exportApk       # build/vt3d-debug.apk, for the owner
./gradlew :app:exportRelease   # build/vt3d.apk, for everyone
```

The release build needs `release.store` and `release.password` in `android/local.properties` and never contains the owner token. The debug build does, so do not share it. Keep the signing key safe: without it, installed apps cannot be updated.

## Tests

```sh
tests/run.sh                    # everything, in parallel
tests/run.sh server algorithm   # only some parts
```
