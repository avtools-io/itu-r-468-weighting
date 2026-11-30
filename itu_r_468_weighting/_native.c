/* Fused streaming DSP. Buffers are native double arrays owned by Python. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <math.h>
#include <stdint.h>
#include <string.h>

/* Odd FIR width: the midpoint lies at the integer interpolation delay. */
enum { HISTORY_WIDTH = 129, MAX_BRANCHES = 6 };

static PyObject *run(PyObject *self, PyObject *args) {
    Py_buffer in = {0}, taps = {0}, coeff = {0}, state = {0}, out = {0};
    int factor, width, branches, mode, cascade;
    double attack, release, display, attenuation, trace_gain;
    if (!PyArg_ParseTuple(args, "y*y*y*w*w*iiiiiddddd", &in, &taps, &coeff, &state,
                          &out, &factor, &width, &branches, &mode, &cascade,
                          &attack, &release, &display, &attenuation, &trace_gain)) return NULL;
    const Py_ssize_t n = in.len / sizeof(double);
    if (factor < 2 || factor > 9 || width != HISTORY_WIDTH ||
        branches < 1 || branches > MAX_BRANCHES ||
        mode < 0 || mode > 2 || (mode == 0) != (attack == 0) ||
        n > PY_SSIZE_T_MAX / factor ||
        (in.len | taps.len | coeff.len | state.len | out.len) % sizeof(double) ||
        ((in.len ? (uintptr_t)in.buf : 0) | (uintptr_t)taps.buf |
         (uintptr_t)coeff.buf | (uintptr_t)state.buf |
         (out.len ? (uintptr_t)out.buf : 0)) % sizeof(double) ||
        taps.len / sizeof(double) != (Py_ssize_t)factor * width ||
        coeff.len / sizeof(double) != (Py_ssize_t)5 * branches ||
        state.len / sizeof(double) != (Py_ssize_t)2 * width + 2 * branches + 3 ||
        out.len / sizeof(double) != (mode == 0 ? n : mode == 1 ? n * factor : 0)) {
        PyErr_SetString(PyExc_ValueError, "invalid DSP buffer dimensions");
        goto error;
    }
    const double *x = in.buf, *h = taps.buf, *b0 = coeff.buf;
    const double *b1 = b0 + branches, *b2 = b1 + branches;
    const double *a1 = b2 + branches, *a2 = a1 + branches;
    double *ring = state.buf, *s1 = ring + 2 * width, *s2 = s1 + branches;
    double *end = s2 + branches, *y = out.buf;
    if (!(end[0] >= 0 && end[0] < width)) {
        PyErr_SetString(PyExc_ValueError, "invalid DSP history position");
        goto error;
    }
    int cursor = (int)end[0];
    double envelope = end[1], indicator = end[2], peak = 0;
    int failed = 0;
    for (Py_ssize_t i = 0; i < n; ++i) {
        if (!isfinite(x[i])) {
            PyErr_SetString(PyExc_ValueError, "samples must be finite");
            goto error;
        }
    }
    double backup[2 * HISTORY_WIDTH + 2 * MAX_BRANCHES + 3];
    memcpy(backup, state.buf, (size_t)state.len);
    for (Py_ssize_t i = 0; i < n; ++i) {
        cursor = cursor == 0 ? width - 1 : cursor - 1;
        ring[cursor] = ring[cursor + width] = x[i];
        const double *history = ring + cursor;
        for (int phase = 0; phase < factor; ++phase) {
            const double *kernel = h + phase * width;
            double sample;
            if (phase == 0) {
                sample = kernel[width / 2] * history[width / 2];
            } else {
                /* Independent accumulators allow SIMD without fast-math. The
                   last tap is separate for the 129-sample history window. */
                double v0 = 0, v1 = 0, v2 = 0, v3 = 0;
                for (int j = 0; j < width - 1; j += 4) {
                    v0 += kernel[j] * history[j];
                    v1 += kernel[j + 1] * history[j + 1];
                    v2 += kernel[j + 2] * history[j + 2];
                    v3 += kernel[j + 3] * history[j + 3];
                }
                sample = (v0 + v1) + (v2 + v3) + kernel[width - 1] * history[width - 1];
            }
            double weighted = 0;
            for (int j = 0; j < branches; ++j) {
                /* Meter Annex 2 uses a cascade; weighted ladders use parallel branches. */
                double v = cascade && j ? weighted : sample;
                double result = b0[j] * v + s1[j];
                s1[j] = b1[j] * v - a1[j] * result + s2[j];
                s2[j] = b2[j] * v - a2[j] * result;
                if (cascade) weighted = result;
                else weighted += result;
            }
            if (!isfinite(weighted)) { failed = 1; break; }
            if (!attack) {
                if (phase == 0) y[i] = weighted;
            } else {
                double magnitude = fabs(weighted * attenuation);
                if (magnitude > envelope) envelope += attack * (magnitude - envelope);
                else envelope *= release;
                indicator += display * (envelope - indicator);
                if (indicator > peak) peak = indicator;
                if (!isfinite(indicator * trace_gain)) { failed = 1; break; }
                if (out.len) y[i * factor + phase] = indicator * trace_gain;
            }
        }
        if (failed) break;
    }
    if (failed) memcpy(state.buf, backup, (size_t)state.len);
    else { end[0] = cursor; end[1] = envelope; end[2] = indicator; }
    PyBuffer_Release(&in); PyBuffer_Release(&taps); PyBuffer_Release(&coeff);
    PyBuffer_Release(&state); PyBuffer_Release(&out);
    if (failed) { PyErr_SetString(PyExc_OverflowError, "non-finite filter output"); return NULL; }
    return PyFloat_FromDouble(peak);
error:
    PyBuffer_Release(&in); PyBuffer_Release(&taps); PyBuffer_Release(&coeff);
    PyBuffer_Release(&state); PyBuffer_Release(&out);
    return NULL;
}

static PyMethodDef methods[] = {{"run", run, METH_VARARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "_native", NULL, -1, methods};
PyMODINIT_FUNC PyInit__native(void) {
    PyObject *result = PyModule_Create(&module);
    if (result && PyModule_AddIntConstant(result, "HISTORY_WIDTH", HISTORY_WIDTH) < 0) {
        Py_DECREF(result);
        return NULL;
    }
    return result;
}
