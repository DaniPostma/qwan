// ---------------------------------------------------------------------------
// qwan-compile — standalone headless compiler driver.
//
// The dataset -> .qbin compiler lives in qwan_compile.cpp as
// qwan_compile_main(); this tiny entry point makes it runnable without the
// retired qwan-studio terminal app.
//
//   qwan-compile [--dataset DIR] [--out FILE] [--jobs N] [--limit N] ...
// ---------------------------------------------------------------------------

int qwan_compile_main(int argc, char** argv);

int main(int argc, char** argv) {
    return qwan_compile_main(argc, argv);
}
