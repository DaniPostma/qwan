// Minimal consumer of the qwan dependency.
//
//   cmake -S examples/consumer -B build/consumer
//   cmake --build build/consumer
//   ./build/consumer/consumer compiled/qwan.qbin "what is a genome"
//
// The .qbin is just a file; there is no server and no dataset directory.

#include <qwan/qbin.hpp>

#include <iostream>
#include <string>

int main(int argc, char** argv) {
    const std::string path = argc > 1 ? argv[1] : "compiled/qwan.qbin";
    const std::string prompt = argc > 2 ? argv[2] : "what is a genome";

    std::string error;
    auto model = qwan::Model::open(path, error);
    if (!model) {
        std::cerr << "cannot open " << path << ": " << error << "\n";
        return 1;
    }

    std::cout << model->inspect();
    std::cout << "\nanswer:\n" << model->ask(prompt) << "\n";
    return 0;
}
