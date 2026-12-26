// QWAN runtime dense kernels: affine linear layer + fused activation.
#include "linear.hpp"

#include <cmath>
#include <cstdint>
#include <limits>
#include <vector>

namespace qwan {
namespace dense {
namespace {

constexpr float kInvSqrt2 = 0.70710678118654752440f;
constexpr float kInvSqrt2Pi = 0.39894228040143267794f;

inline int64_t leading_product(const Shape& shape, bool& ok) {
    int64_t p = 1;
    ok = true;
    if (shape.empty()) return 0;
    for (size_t i = 0; i + 1 < shape.size(); ++i) {
        if (shape[i] < 0) {
            ok = false;
            return 0;
        }
        if (p != 0 && shape[i] != 0 &&
            p > std::numeric_limits<int64_t>::max() / shape[i]) {
            ok = false;
            return 0;
        }
        p *= shape[i];
    }
    return p;
}

int64_t leading_offset(int64_t flat, const Shape& shape,
                       const Strides& strides) {
    int64_t off = 0;
    const int64_t rank = static_cast<int64_t>(shape.size());
    for (int64_t d = rank - 2; d >= 0; --d) {
        const int64_t dim = shape[static_cast<size_t>(d)];
        if (dim <= 0) continue;
        const int64_t idx = flat % dim;
        flat /= dim;
        off += idx * strides[static_cast<size_t>(d)];
    }
    return off;
}

Status make_flat_input(const ConstTensorView& v, int64_t cols,
                       int64_t& rows, std::vector<float>& buffer,
                       ConstTensorView& flat) {
    Status st = check_view(v, "linear input");
    if (!st.ok()) return st;
    if (v.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "linear: expected f32 tensor");
    }
    if (v.rank() < 1) {
        return Status::error(StatusCode::InvalidArgument,
                             "linear: tensor must have rank >= 1");
    }
    if (v.shape.back() != cols) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear: last dimension mismatch");
    }
    bool ok = true;
    rows = leading_product(v.shape, ok);
    if (!ok) {
        return Status::error(StatusCode::InvalidArgument,
                             "linear: shape overflow");
    }
    if (v.rank() == 1) {
        flat = make_f32_view(v.data_as<float>(), {1, cols}, {0, v.strides[0]});
        return Status::success();
    }
    if (v.rank() == 2) {
        flat = make_f32_view(v.data_as<float>(), {v.shape[0], v.shape[1]},
                             v.strides);
        return Status::success();
    }
    if (is_contiguous(v)) {
        flat = make_f32_view(v.data_as<float>(), {rows, cols});
        return Status::success();
    }
    buffer.resize(static_cast<size_t>(rows * cols));
    copy_strided_to_contiguous_f32(v, buffer.data());
    flat = make_f32_view(buffer.data(), {rows, cols});
    return Status::success();
}

Status make_flat_output(TensorView v, int64_t cols, int64_t& rows,
                        std::vector<float>& buffer, TensorView& flat,
                        bool& uses_temp) {
    Status st = check_view(v, "linear output");
    if (!st.ok()) return st;
    if (v.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "linear: output must be f32");
    }
    if (v.rank() < 1) {
        return Status::error(StatusCode::InvalidArgument,
                             "linear: output must have rank >= 1");
    }
    if (v.shape.back() != cols) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear: output last dimension mismatch");
    }
    bool ok = true;
    rows = leading_product(v.shape, ok);
    if (!ok) {
        return Status::error(StatusCode::InvalidArgument,
                             "linear: output shape overflow");
    }
    uses_temp = false;
    if (v.rank() == 1) {
        flat = make_f32_view(v.data_as<float>(), {1, cols}, {0, v.strides[0]});
        return Status::success();
    }
    if (v.rank() == 2) {
        flat = make_f32_view(v.data_as<float>(), {v.shape[0], v.shape[1]},
                             v.strides);
        return Status::success();
    }
    if (is_contiguous(v)) {
        flat = make_f32_view(v.data_as<float>(), {rows, cols});
        return Status::success();
    }
    buffer.resize(static_cast<size_t>(rows * cols));
    flat = make_f32_view(buffer.data(), {rows, cols});
    uses_temp = true;
    return Status::success();
}

Status compute_dz(const ConstTensorView& grad_out,
                  const ConstTensorView& pre_activation, Activation act,
                  int64_t& rows, int64_t& cols, std::vector<float>& dz) {
    Status st = check_view(grad_out, "linear_backward.grad_out");
    if (!st.ok()) return st;
    if (grad_out.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "linear_backward: grad_out must be f32");
    }
    if (grad_out.rank() < 1) {
        return Status::error(StatusCode::InvalidArgument,
                             "linear_backward: grad_out rank >= 1 required");
    }
    if (act != Activation::None) {
        st = check_view(pre_activation, "linear_backward.pre_activation");
        if (!st.ok()) return st;
        if (pre_activation.dtype != DType::F32) {
            return Status::error(StatusCode::DTypeMismatch,
                                 "linear_backward: pre_activation must be f32");
        }
        if (pre_activation.shape != grad_out.shape) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "linear_backward: pre_activation shape mismatch");
        }
    }
    bool ok = true;
    rows = leading_product(grad_out.shape, ok);
    cols = grad_out.shape.back();
    if (!ok) {
        return Status::error(StatusCode::InvalidArgument,
                             "linear_backward: grad_out shape overflow");
    }
    dz.resize(static_cast<size_t>(rows * cols));
    const float* go = grad_out.data_as<float>();
    const int64_t go_col_stride = grad_out.strides.back();
    const float* pre = act != Activation::None
                           ? pre_activation.data_as<float>()
                           : nullptr;
    const int64_t pre_col_stride =
        act != Activation::None ? pre_activation.strides.back() : 0;
    for (int64_t m = 0; m < rows; ++m) {
        const int64_t go_base =
            leading_offset(m, grad_out.shape, grad_out.strides);
        const int64_t pre_base =
            act != Activation::None
                ? leading_offset(m, pre_activation.shape,
                                 pre_activation.strides)
                : 0;
        float* dst = dz.data() + m * cols;
        for (int64_t n = 0; n < cols; ++n) {
            float g = go[go_base + n * go_col_stride];
            if (act != Activation::None) {
                g *= activation_backward(
                    pre[pre_base + n * pre_col_stride], act);
            }
            dst[n] = g;
        }
    }
    return Status::success();
}

Status compute_dx(const std::vector<float>& dz, int64_t rows, int64_t cols_out,
                  const ConstTensorView& weight, const TensorView& grad_x,
                  int64_t num_threads) {
    const int64_t N = weight.shape[0];
    const int64_t K = weight.shape[1];
    if (N != cols_out) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward: weight/grad_out mismatch");
    }
    std::vector<float> tmp;
    TensorView flat_x;
    int64_t out_rows = 0;
    bool uses_temp = false;
    Status st = make_flat_output(grad_x, K, out_rows, tmp, flat_x,
                                 uses_temp);
    if (!st.ok()) return st;
    if (out_rows != rows) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward: grad_x leading shape mismatch");
    }
    ConstTensorView dz_view =
        rows * cols_out > 0
            ? make_f32_view(dz.data(), {rows, cols_out})
            : make_f32_view(static_cast<const float*>(nullptr),
                            {rows, cols_out});
    GemmOptions opts;
    opts.alpha = 1.0f;
    opts.beta = 0.0f;
    opts.num_threads = num_threads;
    st = gemm(dz_view, weight, flat_x, opts);
    if (!st.ok()) return st;
    if (uses_temp) {
        copy_contiguous_to_strided_f32(tmp.data(), grad_x);
    }
    return Status::success();
}

Status compute_dw(const ConstTensorView& x, const std::vector<float>& dz,
                  int64_t rows, int64_t cols_out,
                  const TensorView& grad_w, TensorView* grad_b,
                  int64_t num_threads) {
    Status st = check_view(grad_w, "linear_backward.grad_w");
    if (!st.ok()) return st;
    if (grad_w.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "linear_backward: grad_w must be f32");
    }
    if (grad_w.rank() != 2) {
        return Status::error(StatusCode::InvalidArgument,
                             "linear_backward: grad_w must be rank 2");
    }
    const int64_t N = grad_w.shape[0];
    const int64_t K = grad_w.shape[1];
    if (N != cols_out) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward: grad_w rows must equal out_features");
    }
    if (grad_b != nullptr) {
        st = check_view(*grad_b, "linear_backward.grad_b");
        if (!st.ok()) return st;
        if (grad_b->dtype != DType::F32) {
            return Status::error(StatusCode::DTypeMismatch,
                                 "linear_backward: grad_b must be f32");
        }
        if (grad_b->rank() != 1 || grad_b->shape[0] != N) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "linear_backward: grad_b shape must be [out_features]");
        }
    }

    std::vector<float> x_tmp;
    ConstTensorView flat_x;
    int64_t x_rows = 0;
    st = make_flat_input(x, K, x_rows, x_tmp, flat_x);
    if (!st.ok()) return st;
    if (x_rows != rows) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward: x/grad_out token count mismatch");
    }

    ConstTensorView dz_view =
        rows * cols_out > 0
            ? make_f32_view(dz.data(), {rows, cols_out})
            : make_f32_view(static_cast<const float*>(nullptr),
                            {rows, cols_out});
    GemmOptions opts;
    opts.alpha = 1.0f;
    opts.beta = 0.0f;
    opts.transpose_a = true;  // dZ^T: stored [M, N] -> logical [N, M]
    opts.num_threads = num_threads;
    st = gemm(dz_view, flat_x, grad_w, opts);
    if (!st.ok()) return st;

    if (grad_b != nullptr) {
        std::vector<float> bsum(static_cast<size_t>(N > 0 ? N : 0), 0.0f);
        for (int64_t m = 0; m < rows; ++m) {
            const float* row = dz.data() + m * cols_out;
            for (int64_t n = 0; n < N; ++n) {
                bsum[static_cast<size_t>(n)] += row[n];
            }
        }
        float* bptr = grad_b->data_as<float>();
        const int64_t bstride = grad_b->strides[0];
        for (int64_t n = 0; n < N; ++n) {
            bptr[n * bstride] = bsum[static_cast<size_t>(n)];
        }
    }
    return Status::success();
}

void epilogue_linear(TensorView out, int64_t rows, int64_t cols,
                     const float* bias, Activation act,
                     TensorView* pre_out) {
    if (bias == nullptr && act == Activation::None && pre_out == nullptr) {
        return;
    }
    float* optr = out.data_as<float>();
    const int64_t ocol = out.strides.back();
    float* preptr =
        pre_out != nullptr ? pre_out->data_as<float>() : nullptr;
    const int64_t precol = pre_out != nullptr ? pre_out->strides.back() : 0;
    for (int64_t m = 0; m < rows; ++m) {
        const int64_t obase =
            leading_offset(m, out.shape, out.strides);
        const int64_t pbase =
            pre_out != nullptr
                ? leading_offset(m, pre_out->shape, pre_out->strides)
                : 0;
        for (int64_t n = 0; n < cols; ++n) {
            float* op = optr + obase + n * ocol;
            float z = *op;
            if (bias != nullptr) z += bias[n];
            if (preptr != nullptr) {
                preptr[pbase + n * precol] = z;
            }
            *op = activation_forward(z, act);
        }
    }
}

Status validate_weight(const ConstTensorView& weight, const char* who) {
    Status st = check_view(weight, "linear.weight");
    if (!st.ok()) return st;
    if (weight.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             std::string(who) + ": weight must be f32");
    }
    if (weight.rank() != 2) {
        return Status::error(StatusCode::InvalidArgument,
                             std::string(who) + ": weight must be rank 2");
    }
    return Status::success();
}

}  // namespace

float activation_forward(float x, Activation act) {
    switch (act) {
        case Activation::None:
            return x;
        case Activation::ReLU:
            return x > 0.0f ? x : 0.0f;
        case Activation::GELU:
            return 0.5f * x * (1.0f + std::erf(x * kInvSqrt2));
        case Activation::SiLU: {
            const float s =
                x >= 0.0f
                    ? 1.0f / (1.0f + std::exp(-x))
                    : std::exp(x) / (1.0f + std::exp(x));
            return x * s;
        }
    }
    return x;
}

float activation_backward(float pre, Activation act) {
    switch (act) {
        case Activation::None:
            return 1.0f;
        case Activation::ReLU:
            return pre > 0.0f ? 1.0f : 0.0f;
        case Activation::GELU: {
            const float cdf =
                0.5f * (1.0f + std::erf(pre * kInvSqrt2));
            const float pdf =
                std::exp(-0.5f * pre * pre) * kInvSqrt2Pi;
            return cdf + pre * pdf;
        }
        case Activation::SiLU: {
            const float sig =
                pre >= 0.0f
                    ? 1.0f / (1.0f + std::exp(-pre))
                    : std::exp(pre) / (1.0f + std::exp(pre));
            return sig + pre * sig * (1.0f - sig);
        }
    }
    return 1.0f;
}

Status linear_forward(const ConstTensorView& x, const ConstTensorView& weight,
                      const float* bias, const TensorView& out,
                      Activation activation, int num_threads,
                      TensorView* pre_activation_out) {
    Status st = validate_weight(weight, "linear_forward");
    if (!st.ok()) return st;
    st = check_view(x, "linear_forward.x");
    if (!st.ok()) return st;
    if (x.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "linear_forward: x must be f32");
    }
    st = check_view(out, "linear_forward.out");
    if (!st.ok()) return st;
    if (out.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "linear_forward: out must be f32");
    }
    if (x.rank() < 1) {
        return Status::error(StatusCode::InvalidArgument,
                             "linear_forward: x must have rank >= 1");
    }
    const int64_t N = weight.shape[0];
    const int64_t K = weight.shape[1];
    if (x.shape.back() != K) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_forward: x last dim must equal in_features");
    }
    if (out.rank() != x.rank()) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_forward: out rank mismatch");
    }
    for (size_t i = 0; i + 1 < x.shape.size(); ++i) {
        if (out.shape[i] != x.shape[i]) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "linear_forward: out leading shape mismatch");
        }
    }
    if (out.shape.back() != N) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_forward: out last dim must equal out_features");
    }
    if (pre_activation_out != nullptr) {
        st = check_view(*pre_activation_out,
                        "linear_forward.pre_activation_out");
        if (!st.ok()) return st;
        if (pre_activation_out->dtype != DType::F32 ||
            pre_activation_out->shape != out.shape) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "linear_forward: pre_activation_out must be f32 with out shape");
        }
    }

    std::vector<float> x_tmp;
    ConstTensorView flat_x;
    int64_t rows = 0;
    st = make_flat_input(x, K, rows, x_tmp, flat_x);
    if (!st.ok()) return st;

    std::vector<float> out_tmp;
    TensorView flat_out;
    int64_t out_rows = 0;
    bool uses_temp = false;
    st = make_flat_output(out, N, out_rows, out_tmp, flat_out, uses_temp);
    if (!st.ok()) return st;
    if (out_rows != rows) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_forward: inconsistent batch size");
    }

    GemmOptions gopts;
    gopts.alpha = 1.0f;
    gopts.beta = 0.0f;
    gopts.transpose_a = false;
    gopts.transpose_b = true;  // weight stored [out, in]
    gopts.num_threads = num_threads;
    st = gemm(flat_x, weight, flat_out, gopts);
    if (!st.ok()) return st;
    if (uses_temp) {
        copy_contiguous_to_strided_f32(out_tmp.data(), out);
    }

    epilogue_linear(out, rows, N, bias, activation, pre_activation_out);
    return Status::success();
}

Status linear_backward(const ConstTensorView& x, const ConstTensorView& weight,
                       const ConstTensorView& grad_out,
                       const ConstTensorView& pre_activation,
                       Activation activation, const TensorView& grad_x,
                       const TensorView& grad_w, TensorView* grad_b,
                       int num_threads) {
    Status st = validate_weight(weight, "linear_backward");
    if (!st.ok()) return st;
    st = check_view(x, "linear_backward.x");
    if (!st.ok()) return st;
    if (x.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "linear_backward: x must be f32");
    }
    const int64_t N = weight.shape[0];
    const int64_t K = weight.shape[1];
    if (x.rank() < 1 || x.shape.back() != K) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward: x last dim must equal in_features");
    }
    int64_t rows = 0, cols = 0;
    std::vector<float> dz;
    st = compute_dz(grad_out, pre_activation, activation, rows, cols, dz);
    if (!st.ok()) return st;
    if (cols != N) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward: grad_out last dim must equal out_features");
    }
    bool ok = true;
    const int64_t x_rows = leading_product(x.shape, ok);
    if (!ok || x_rows != rows) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward: x/grad_out leading shape mismatch");
    }
    st = check_view(grad_x, "linear_backward.grad_x");
    if (!st.ok()) return st;
    if (grad_x.dtype != DType::F32 || grad_x.shape != x.shape) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward: grad_x must be f32 with x shape");
    }
    if (grad_w.rank() != 2 || grad_w.shape != weight.shape) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward: grad_w must have weight shape");
    }
    st = compute_dx(dz, rows, cols, weight, grad_x, num_threads);
    if (!st.ok()) return st;
    st = compute_dw(x, dz, rows, cols, grad_w, grad_b, num_threads);
    if (!st.ok()) return st;
    return Status::success();
}

Status linear_backward_data(const ConstTensorView& weight,
                            const ConstTensorView& grad_out,
                            const ConstTensorView& pre_activation,
                            Activation activation, const TensorView& grad_x,
                            int num_threads) {
    Status st = validate_weight(weight, "linear_backward_data");
    if (!st.ok()) return st;
    int64_t rows = 0, cols = 0;
    std::vector<float> dz;
    st = compute_dz(grad_out, pre_activation, activation, rows, cols, dz);
    if (!st.ok()) return st;
    if (cols != weight.shape[0]) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward_data: grad_out last dim must equal out_features");
    }
    return compute_dx(dz, rows, cols, weight, grad_x, num_threads);
}

Status linear_backward_weight(const ConstTensorView& x,
                              const ConstTensorView& grad_out,
                              const ConstTensorView& pre_activation,
                              Activation activation, const TensorView& grad_w,
                              TensorView* grad_b, int num_threads) {
    Status st = check_view(grad_w, "linear_backward_weight.grad_w");
    if (!st.ok()) return st;
    if (grad_w.dtype != DType::F32 || grad_w.rank() != 2) {
        return Status::error(StatusCode::InvalidArgument,
                             "linear_backward_weight: grad_w must be f32 rank 2");
    }
    int64_t rows = 0, cols = 0;
    std::vector<float> dz;
    st = compute_dz(grad_out, pre_activation, activation, rows, cols, dz);
    if (!st.ok()) return st;
    if (cols != grad_w.shape[0]) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward_weight: grad_out last dim must equal grad_w rows");
    }
    st = check_view(x, "linear_backward_weight.x");
    if (!st.ok()) return st;
    if (x.dtype != DType::F32 || x.rank() < 1 ||
        x.shape.back() != grad_w.shape[1]) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward_weight: x last dim must equal grad_w cols");
    }
    bool ok = true;
    if (leading_product(x.shape, ok) != rows || !ok) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear_backward_weight: x/grad_out token mismatch");
    }
    return compute_dw(x, dz, rows, cols, grad_w, grad_b, num_threads);
}

}  // namespace dense
}  // namespace qwan
