-- 0003_one_row_per_model_file: the list of the local models (backend/llm/library.py) has one row for each file. Two requests at
-- the same moment must not both add it.
CREATE UNIQUE INDEX model_configs_local_file ON model_configs (source) WHERE runtime = 'llama.cpp';
