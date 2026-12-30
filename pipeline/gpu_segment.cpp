// Runs a TensorRT engine for masks.py: float32 images on stdin, float32 scores on stdout.
// Build: g++ -O2 -o gpu_segment gpu_segment.cpp -I/usr/local/cuda/include -L/usr/local/cuda/lib64 -lnvinfer -lcudart
// Engine, about 9 minutes on the Jetson Nano, from isnet-general-use.onnx with only its first output kept:
// trtexec --onnx=isnet-1024.onnx --fp16 --workspace=400 --avgTiming=1 --saveEngine=isnet-1024.engine
#include <NvInfer.h>
#include <cuda_runtime.h>
#include <cstdio>
#include <fstream>
#include <iterator>
#include <vector>

struct Log : nvinfer1::ILogger {
    void log(Severity level, const char *text) noexcept override {
        if (level <= Severity::kERROR) fprintf(stderr, "%s\n", text);
    }
} logger;

size_t floats(nvinfer1::Dims shape) {
    size_t count = 1;
    for (int i = 0; i < shape.nbDims; i++) count *= shape.d[i];
    return count;
}

int main(int count, char **arguments) {
    if (count != 2) return 2;
    std::ifstream file(arguments[1], std::ios::binary);
    std::vector<char> data((std::istreambuf_iterator<char>(file)), {});
    auto *runtime = nvinfer1::createInferRuntime(logger);
    auto *engine = runtime && !data.empty() ? runtime->deserializeCudaEngine(data.data(), data.size()) : nullptr;
    auto *context = engine ? engine->createExecutionContext() : nullptr;
    if (!context || engine->getNbBindings() != 2) return 1;
    std::vector<char>().swap(data);
    const int input = engine->bindingIsInput(0) ? 0 : 1, output = 1 - input;
    const size_t in = floats(engine->getBindingDimensions(input)), out = floats(engine->getBindingDimensions(output));
    if (in != 3 * 1024 * 1024 || out != 1024 * 1024) return 1; // masks.py would wait forever for another size
    // The Jetson shares one memory between CPU and GPU, so pinned buffers need no copies.
    void *host[2], *device[2];
    for (int i : {input, output})
        if (cudaHostAlloc(&host[i], (i == input ? in : out) * 4, cudaHostAllocMapped) ||
            cudaHostGetDevicePointer(&device[i], host[i], 0)) return 1;
    cudaStream_t stream;
    if (cudaStreamCreate(&stream)) return 1;
    while (fread(host[input], 4, in, stdin) == in) {
        if (!context->enqueueV2(device, stream, nullptr) || cudaStreamSynchronize(stream)) return 1;
        if (fwrite(host[output], 4, out, stdout) != out || fflush(stdout)) return 1;
    }
    return 0;
}
