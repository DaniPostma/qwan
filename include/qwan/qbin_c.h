#ifndef QWAN_QBIN_C_H
#define QWAN_QBIN_C_H

#ifdef __cplusplus
extern "C" {
#endif

/* Open a .qbin. Returns NULL on failure. */
void* qwan_open(const char* path);

/* Ask a prompt. Returns a malloc'd string or NULL; free with qwan_free. */
char* qwan_ask(void* model, const char* prompt);

void qwan_reset(void* model);
void qwan_close(void* model);
void qwan_free(char* text);

/* Reserved for a future thread-local error string. */
const char* qwan_last_error(void* model);

#ifdef __cplusplus
}
#endif

#endif
