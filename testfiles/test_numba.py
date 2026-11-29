try:
    import numba
    print("Numba version:", numba.__version__)
except ImportError:
    print("Numba not installed")
