// How much memory would the engine take for a model of every kind it knows, in the size of real ones?
//
// For fit_in_container.py. The engine's own test program knows the settings of a tiny model of each kind, so it is included
// here; the Dockerfile lets it multiply the widths by WIDER first. A model is built from these settings, without weights and
// without allocating its memory, and the engine says how much it would be. One line of JSON for each kind:
//
//   {"kind": "llama-dense", "context": <bytes>, "compute": <bytes>, "given": {"llama.block_count": 2, ...}, "understood": {...}}
//
// "given" has every setting there is, also those that mean nothing to this kind. "understood" is what the engine made of it;
// it is missing for the few kinds whose settings the engine cannot write.
//
// usage: every-kind <directory of the engine> <how many times as wide> <how many tokens a conversation may have>

#include <cstdint>
static uint32_t WIDER = 1;

#define main main_of_the_test
#include "test-llama-archs.cpp"
#undef main
#include "../src/llama-model-saver.h"
#include "../src/llama-model.h"

#include <sys/wait.h>
#include <unistd.h>

#include <map>
#include <set>

// The whole numbers, alone or in lists. Nothing else decides about memory.
static void print_settings(const gguf_context * settings) {
    const char * comma = "";
    for (int64_t i = 0; i < gguf_get_n_kv(settings); i++) {
        const std::string key = gguf_get_key(settings, i);
        const gguf_type  type = gguf_get_kv_type(settings, i);
        if (key.rfind("tokenizer.", 0) == 0) {
            continue;
        }
        if (type == GGUF_TYPE_UINT32) {
            printf("%s\"%s\": %u", comma, key.c_str(), gguf_get_val_u32(settings, i));
            comma = ", ";
        } else if (type == GGUF_TYPE_ARRAY) {
            const gguf_type kind = gguf_get_arr_type(settings, i);
            const void *    data = gguf_get_arr_n(settings, i) ? gguf_get_arr_data(settings, i) : nullptr;
            if (kind != GGUF_TYPE_UINT32 && kind != GGUF_TYPE_INT32 && kind != GGUF_TYPE_BOOL) {
                continue;
            }
            printf("%s\"%s\": [", comma, key.c_str());
            for (size_t n = 0; n < gguf_get_arr_n(settings, i); n++) {
                const int64_t number = kind == GGUF_TYPE_BOOL ? ((const int8_t *) data)[n] : kind == GGUF_TYPE_INT32
                    ? ((const int32_t *) data)[n] : ((const uint32_t *) data)[n];
                printf("%s%" PRId64, n ? ", " : "", number);
            }
            printf("]");
            comma = ", ";
        }
    }
}

static int measure(gguf_context * settings, const std::string & kind, uint32_t tokens) {
    llama_model_params model_params = llama_model_default_params();
    ggml_backend_dev_t no_devices[] = { nullptr };
    model_params.no_alloc = true;
    model_params.devices  = no_devices;
    model_params.progress_callback = [](float, void *) { return true; };
    llama_model * model = llama_model_init_from_user(settings, [](ggml_tensor *, void *) {}, nullptr, model_params);
    if (!model) {
        return 1;
    }
    // As the server does it for pai-llm.service: one conversation, and one answer at a time.
    llama_context_params params = llama_context_default_params();
    params.n_ctx         = tokens;
    params.n_batch       = 128;
    params.n_ubatch      = 128;
    params.n_seq_max     = 1;
    params.n_outputs_max = 1;
    params.swa_full      = false;
    llama_context * context = llama_init_from_model(model, params);
    if (!context) {
        return 1;
    }
    size_t remembered = 0, work = 0;
    for (const auto & [buffer, memory] : llama_get_memory_breakdown(context)) {
        remembered += memory.context;
        work       += memory.compute;
    }
    printf("{\"kind\": \"%s\", \"context\": %zu, \"compute\": %zu, \"given\": {", kind.c_str(), remembered, work);
    print_settings(settings);
    if (llama_arch_supports_save(model->arch)) {
        llama_model_saver understood(model);
        understood.add_kv_from_model();
        printf("}, \"understood\": {");
        print_settings(understood.gguf_ctx);
    }
    printf("}}\n");
    return 0;
}

// The second way to make a model wider: only what is plainly a width, without what the test program derives from it. For
// kinds with parts whose size does not depend on the width. Where the conversation is remembered with a single head, it
// stays one: these kinds (DeepSeek, for example) compress everything into it.
static void widen(gguf_context * settings, uint32_t times) {
    static const std::set<std::string> widths = {
        "embedding_length", "feed_forward_length", "expert_feed_forward_length", "expert_shared_feed_forward_length",
        "attention.head_count", "attention.head_count_kv",
    };
    std::map<std::string, uint32_t> wider; // first look, then change: a value that is set anew goes to the end of the list
    for (int64_t i = 0; i < gguf_get_n_kv(settings); i++) {
        const std::string key = gguf_get_key(settings, i);
        const std::string name = key.substr(key.find('.') + 1);
        if (!widths.count(name) || gguf_get_kv_type(settings, i) != GGUF_TYPE_UINT32) {
            continue;
        }
        const uint32_t number = gguf_get_val_u32(settings, i);
        wider[key] = name == "attention.head_count_kv" && number == 1 ? 1 : times * number;
    }
    for (const auto & [key, number] : wider) {
        gguf_set_val_u32(settings, key.c_str(), number);
    }
}

int main(int argc, char ** argv) {
    if (argc != 4) {
        return 2;
    }
    const uint32_t times = std::stoul(argv[2]), tokens = std::stoul(argv[3]);
    llama_log_set([](ggml_log_level, const char *, void *) {}, nullptr);
    ggml_backend_load_all_from_path(argv[1]);
    for (const llm_arch & arch : llama_arch_all()) {
        for (const bool experts : { false, true }) {
            if (arch == LLM_ARCH_UNKNOWN || (experts ? !moe_implemented(arch) : moe_mandatory(arch))) {
                continue;
            }
            const std::string kind = std::string(llama_arch_name(arch)) + (experts ? "-moe" : "-dense");
            bool built = false;
            for (int attempt = 0; attempt < 2 && !built; attempt++) {
                // In a process of its own: settings that do not go together end it.
                fflush(stdout);
                const pid_t child = fork();
                if (child == 0) {
                    fclose(stderr);
                    WIDER = attempt == 0 ? times : 1;
                    gguf_context_ptr settings = get_gguf_ctx(arch, experts);
                    if (attempt == 1) {
                        widen(settings.get(), times);
                    }
                    const int outcome = measure(settings.get(), kind, tokens);
                    fflush(stdout);
                    _exit(outcome);
                }
                int status = 0;
                waitpid(child, &status, 0);
                built = WIFEXITED(status) && WEXITSTATUS(status) == 0;
            }
            if (!built) {
                printf("{\"kind\": \"%s\"}\n", kind.c_str());
            }
        }
    }
    return 0;
}
