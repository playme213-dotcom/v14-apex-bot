with open('/home/local-ai/v21/run_microstructure_specialist_suite.py', 'r') as f:
    text = f.read()

# Add JSON serializer helper
helper = """
def np_json_default(obj):
    if isinstance(obj, (np.integer, np.int64, np.int32)):
        return int(obj)
    elif isinstance(obj, (np.floating, np.float64, np.float32)):
        return float(obj)
    elif isinstance(obj, np.ndarray):
        return obj.tolist()
    return str(obj)
"""

text = helper + text
text = text.replace("json.dump(output_data, f, indent=2)", "json.dump(output_data, f, indent=2, default=np_json_default)")

with open('/home/local-ai/v21/run_microstructure_specialist_suite.py', 'w') as f:
    f.write(text)

print("Patched run_microstructure_specialist_suite.py successfully.")
