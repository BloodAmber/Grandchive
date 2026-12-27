// One private, pipe-only worker. A Vulkan worker sends a one-line ready
// record before receiving requests. CPU mode keeps the original wire format.
// Wire format (little endian): UTF-8 byte count and text -> token count and 1024 floats.
#include <windows.h>
#include <fcntl.h>
#include <io.h>
#include <math.h>
#include <string.h>
#include "llama.h"

enum { WIDTH = 1024, MAX_CONTEXT = 32768, MAX_BYTES = 8 * 1024 * 1024 };
static struct llama_context *ctx;
static struct llama_model *model;
static int capacity;
static bool vulkan;

// Keep the Vulkan plugin outside the CPU loader's search directory. The
// fallback process never loads the Vulkan driver, even if it crashed here.
static ggml_backend_dev_t select_vulkan(void) {
    ggml_backend_reg_t reg = ggml_backend_load("../vulkan/ggml-vulkan.dll");
    if (!reg) return NULL;
    ggml_backend_dev_t best = NULL;
    bool discrete = false;
    size_t available = 0;
    for (size_t i = 0; i < ggml_backend_reg_dev_count(reg); i++) {
        ggml_backend_dev_t dev = ggml_backend_reg_dev_get(reg, i);
        struct ggml_backend_dev_props props = {0};
        ggml_backend_dev_get_props(dev, &props);
        bool dedicated = props.type == GGML_BACKEND_DEVICE_TYPE_GPU;
        if (!dedicated && props.type != GGML_BACKEND_DEVICE_TYPE_IGPU) continue;
        const char *desc = props.description;
        if (!desc || strstr(desc, "llvmpipe") || strstr(desc, "SwiftShader") ||
            strstr(desc, "Microsoft Basic Render")) continue;
        size_t bytes = props.memory_free ? props.memory_free : props.memory_total;
        // Leave headroom for the display, KV cache and compute buffers.
        if (bytes && bytes < 1024ULL * 1024 * 1024) continue;
        if (!best || (dedicated && !discrete) || (dedicated == discrete && bytes > available)) {
            best = dev;
            discrete = dedicated;
            available = bytes;
        }
    }
    return best;
}

static void log_line(enum ggml_log_level level, const char *text, void *ignored) {
    (void)ignored;
    if (level == GGML_LOG_LEVEL_ERROR || level == GGML_LOG_LEVEL_WARN ||
        (vulkan && (strstr(text, "offloaded") || strstr(text, "model buffer size")))) {
        fputs(text, stderr);
        fflush(stderr);
    }
}

static bool context_for(int tokens) {
    int needed = 1024;
    while (needed < tokens) needed *= 2;
    if (ctx && capacity >= needed && capacity <= 4 * needed) return true;
    if (ctx) llama_free(ctx);
    struct llama_context_params p = llama_context_default_params();
    p.n_ctx = p.n_batch = needed;
    p.n_ubatch = 512;
    DWORD cores = GetActiveProcessorCount(ALL_PROCESSOR_GROUPS);
    p.n_threads = p.n_threads_batch = cores > 8 ? 6 : cores > 3 ? cores / 2 : 2;
    p.embeddings = true;
    p.pooling_type = LLAMA_POOLING_TYPE_LAST;
    p.offload_kqv = vulkan;
    ctx = llama_init_from_model(model, p);
    capacity = needed;
    return ctx != NULL;
}

static bool embed(const char *text, int len) {
    const struct llama_vocab *vocab = llama_model_get_vocab(model);
    // Qwen byte-level BPE uses at most one token per input byte. Reserve EOS.
    llama_token *ids = malloc(((size_t)len + 2) * sizeof(*ids));
    if (!ids) return false;
    int count = llama_tokenize(vocab, text, len, ids, len + 1, false, false);
    if (count < 0) { free(ids); return false; }
    float result[WIDTH] = {0};
    int start = 0;
    bool ok = false;
    do {
        int size = count - start;
        if (size >= MAX_CONTEXT) size = MAX_CONTEXT - 1;
        if (!context_for(size + 1)) goto done;
        llama_token *part = ids + start;
        llama_token saved = start + size < count ? part[size] : 0;
        part[size] = llama_vocab_eos(vocab);
        llama_memory_clear(llama_get_memory(ctx), false);
        if (llama_decode(ctx, llama_batch_get_one(part, size + 1)) != 0) goto done;
        part[size] = saved;
        const float *vector = llama_get_embeddings_seq(ctx, 0);
        if (!vector) goto done;
        double sq = 0;
        for (int j = 0; j < WIDTH; j++) sq += (double)vector[j] * vector[j];
        if (!(sq > 0) || !isfinite(sq)) goto done;
        double weight = (size ? size : 1) / sqrt(sq);
        for (int j = 0; j < WIDTH; j++) result[j] += (float)(vector[j] * weight);
        start += size;
    } while (start < count);
    uint32_t used = count + (count ? (count + MAX_CONTEXT - 2)/(MAX_CONTEXT - 1) : 1);
    ok = fwrite(&used, sizeof(used), 1, stdout) == 1 &&
         fwrite(result, sizeof(result), 1, stdout) == 1 && fflush(stdout) == 0;
done:
    free(ids);
    return ok;
}

int main(int argc, char **argv) {
    vulkan = argc == 2 && strcmp(argv[1], "--vulkan") == 0;
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    llama_log_set(log_line, NULL);
    ggml_backend_load_all_from_path(".");
    if (!ggml_backend_dev_by_type(GGML_BACKEND_DEVICE_TYPE_CPU)) return 2;
    ggml_backend_dev_t devices[2] = {NULL, NULL};
    if (vulkan) {
        devices[0] = select_vulkan();
        if (!devices[0]) {
            fputs("[Qwen3] No suitable Vulkan device available.\n", stderr);
            return 7;
        }
    }
    llama_backend_init();
    struct llama_model_params p = llama_model_default_params();
    p.n_gpu_layers = vulkan ? -1 : 0;
    if (vulkan) {
        p.devices = devices;
        p.main_gpu = 0;
        p.split_mode = LLAMA_SPLIT_MODE_NONE;
    }
    model = llama_model_load_from_file("../Qwen3-Embedding-0.6B-Q8_0.gguf", p);
    if (!model || llama_model_n_embd_out(model) != WIDTH ||
        llama_vocab_eos(llama_model_get_vocab(model)) == LLAMA_TOKEN_NULL) return 3;
    if (vulkan) {
        const char *name = ggml_backend_dev_description(devices[0]);
        if (fprintf(stdout, "WK-VK1 %.256s\n", name) < 0 || fflush(stdout) != 0) return 8;
    }
    int status = 0;
    uint32_t bytes;
    while (fread(&bytes, sizeof(bytes), 1, stdin) == 1) {
        if (bytes > MAX_BYTES) { status = 4; break; }
        char *text = malloc(bytes + 1);
        if (!text || fread(text, 1, bytes, stdin) != bytes) { free(text); status = 5; break; }
        text[bytes] = 0;
        bool ok = embed(text, (int)bytes);
        free(text);
        if (!ok) { status = 6; break; }
    }
    if (ctx) llama_free(ctx);
    llama_model_free(model);
    llama_backend_free();
    return status;
}
