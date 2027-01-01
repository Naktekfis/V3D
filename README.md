<p align="center"><img src="logo/v3d-512.png" width="120" alt="V3D logo"></p>

# V3D (Video to 3D)

Film an object with an Android phone and get a clean low-poly 3D model back. The app uploads the video by itself, a Jetson Nano turns it into a textured GLB, and the model opens in the app, where it can be turned around and shared.

## Using the app

1. Install `v3d.apk` from the [releases](../../releases). Android 8.0 or later. There is no account and nothing to set up.
2. Put the object on a table with some room around it and good light.
3. Walk around it slowly, one full loop, keeping the whole object in view. The ring fills in for every side that was filmed well, and the app says so when you go too fast or the picture is dark or blurred.
4. Leave the rest to the app. Uploads wait for WiFi unless mobile data is allowed in the settings. A quick model arrives first; a finer one replaces it by itself later.
5. Open the object to use it:
   - **Rapikan** cuts off leftovers, sets the object upright and adjusts the brightness. The original is kept.
   - **Ruangan** shows it in your room through Google Scene Viewer, on phones with ARCore. The model is on a temporary address for one hour.
   - **Bagikan** makes a link that opens in any browser until you turn it off, a WhatsApp sticker, a turning video, a portrait, an STL file for 3D printing, or the GLB itself.

A printed mat from [`mat/`](mat) is optional. With one of them under the object the app also shows its real size and volume; without a mat you only get the shape. With the mat you can also hold the phone still and turn the mat with the object on it; the ring then counts good filming time, so check yourself that the mat made a full turn. Print it at 100% and lay it completely flat. `v3d-alas-a4-potong-dua.pdf` holds two A4 mats on one A3 sheet, to be cut in half. The volume is that of the outer shape, so a cup counts as if it were full. One height is enough: hold the phone low, about 15 to 25 degrees above the table, so the top of the object shows only as a thin strip.

What it does not do well: transparent, mirror-like or very thin objects; hollows (a cup comes out solid); the side the object stands on.

## How it works

| Folder | Part |
|---|---|
| `android/` | Kotlin app: guided recording, resumable upload, 3D viewer |
| `server/` | HTTPS job server and the worker that feeds the pipeline, Python standard library only |
| `pipeline/` | Video to `model.glb` and `metrics.json` |
| `jetson/` | Containers for a Jetson Nano and the switch between projects |
| `mat/` | Printable tracking mats and their generator |

The pipeline picks sharp frames, finds the camera positions (COLMAP, or the tags on the mat), cuts the object out of every frame (IS-Net), carves a solid shape from the outlines, then simplifies it and bakes the texture. The app gets the preset `fast` first and `detail` afterwards. `preview` lies in between and is still used by older versions of the app.

Processing time on a Jetson Nano 4 GB, after the upload:

| Preset | On a mat | Without a mat, measured before the latest speed-ups |
|---|---|---|
| `fast` | 1 min 53 s | 5 min 20 s |
| `preview` | 3 min 14 s | 8 and 11 min |

Recordings are processed one at a time, in the order they arrive. The finer model of an earlier recording steps aside for a new one.

Phones register themselves on first start. Guests have daily limits, set at the top of `server/server.py`. `server/invite.py list` and `revoke` manage them.

## Run your own server

You need Docker, Python 3 and OpenSSL. The commands start in the root of the repository.

1. Create the keys. This prints the lines for `android/local.properties`, including your private owner token:

   ```sh
   python3 server/setup.py --url https://ADDRESS:8443
   ```

   Add `--vpn-url https://PUBLIC-ADDRESS:8443` if the server is also reachable from outside, for example through Tailscale Funnel in raw TCP mode. The app checks the certificate fingerprint, so TLS must end at this server.

   Links and the room view need a second, ordinary HTTPS address: the same public host on port 443, with a normal certificate, forwarded to the port given to `server.py --share-port`. That port only answers for active links. With Tailscale: `tailscale funnel --bg --https=443 http://SERVER:8080`. Never forward port 443 to the main port 8443.

2. Start the server:

   ```sh
   server/run.sh
   ```

3. Put `isnet-general-use.onnx` in `.cache/models/` and build the pipeline. The build checks the file's hash:

   ```sh
   docker build -t v3d-pipeline -f pipeline/Dockerfile .
   pipeline/run.sh --type video --input object.mp4 --out result --preset preview
   ```

4. Run `server/worker.py` as a service. `server/v3d-worker-laptop.service` does this on a laptop. On a Jetson, use the containers below instead of steps 2 to 4.

### On a Jetson Nano

`jetson/install.sh` builds and starts the server, the worker and Tailscale as three containers. The worker uses the GPU and the video decoder through the NVIDIA runtime of JetPack 4.6. It expects `server/`, `pipeline/` and `jetson/` next to three folders that are not in this repository: `bundle/` (Python and COLMAP for arm64), `models/` (`isnet-general-use.onnx`) and `gpu/` (see `pipeline/gpu_segment.cpp` for the build steps).

```sh
sudo sh jetson/install.sh             # also after every update
sudo sh jetson/project.sh off v3d     # free the memory for something else
sudo sh jetson/project.sh on v3d      # stops the other project, then starts this one
sudo sh jetson/project.sh status
```

The Nano has memory for one project at a time. Any container joins the switch with `docker run --label project=NAME`. Switching off in the middle of a recording is safe: it starts again when V3D is back on.

## Build the app

JDK 17 and the Android SDK (platform 35) are required.

```sh
cd android
./gradlew :app:exportApk       # build/v3d-debug.apk, for the owner
./gradlew :app:exportRelease   # build/v3d.apk, for everyone
```

The release build needs `release.store` and `release.password` in `android/local.properties` and never contains the owner token. The debug build does, so do not share it. Keep the signing key safe: without it, installed apps cannot be updated.

## Tests

```sh
tests/run.sh                    # everything, in parallel
tests/run.sh server algorithm   # only some parts
tests/run.sh recordings         # real recordings against accepted results, about 10 minutes
```
