// Isolated GNU-link test with the same static libopus as the host.
#include "src/audio_encoder.h"
#include <opus/opus_multistream.h>
#include <cstdio>
#include <cstdlib>
#include <new>

namespace {
  bool inject_after_create = false;
  bool fail_next_allocation = false;
  unsigned created = 0;
  unsigned destroyed = 0;
}

void *operator new(std::size_t size) {
  if (fail_next_allocation) {
    fail_next_allocation = false;
    throw std::bad_alloc();
  }
  if (auto *memory = std::malloc(size ? size : 1)) return memory;
  throw std::bad_alloc();
}

void operator delete(void *memory) noexcept { std::free(memory); }
void operator delete(void *memory, std::size_t) noexcept { std::free(memory); }

extern "C" {
  OpusMSEncoder *__real_opus_multistream_encoder_create(opus_int32, int, int, int, const unsigned char *, int, int *);
  void __real_opus_multistream_encoder_destroy(OpusMSEncoder *);

  OpusMSEncoder *__wrap_opus_multistream_encoder_create(opus_int32 rate, int channels, int streams, int coupled,
                                                        const unsigned char *mapping, int application, int *error) {
    auto *encoder = __real_opus_multistream_encoder_create(rate, channels, streams, coupled, mapping, application, error);
    if (encoder) {
      ++created;
      fail_next_allocation = inject_after_create;
    }
    return encoder;
  }

  void __wrap_opus_multistream_encoder_destroy(OpusMSEncoder *encoder) {
    if (encoder) ++destroyed;
    __real_opus_multistream_encoder_destroy(encoder);
  }
}

int main() {
  audio::session_profile_t profile;
  // Force a real string copy when the validated profile is retained.
  profile.source_path.assign(256, 'x');
  std::string error;
  bool caught = false;
  bool retried = false;
  unsigned retained = 0;
  {
    audio::opus_encoder_t encoder;
    inject_after_create = true;
    try {
      encoder.initialize(profile, error);
    } catch (const std::bad_alloc &) {
      caught = true;
    }
    inject_after_create = false;
    fail_next_allocation = false;
    retained = created - destroyed;
    retried = encoder.initialize(profile, error);
  }
  std::printf("injected_exception=%d retained_after_unwind=%u retry=%d created=%u destroyed=%u\n",
              caught, retained, retried, created, destroyed);
  return caught && retained == 0 && retried && created == 2 && destroyed == created ? 0 : 1;
}
