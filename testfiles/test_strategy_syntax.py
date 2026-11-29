import py_compile
try:
    py_compile.compile('/home/local-ai/v21/v14 strategy/V14_P3_LOG_SHADOW_HANDOFF_FIXED.py', doraise=True)
    print("SUCCESS: V14 Strategy syntax is valid.")
except Exception as e:
    print("ERROR:", e)
