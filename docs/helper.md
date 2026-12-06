## UV.LOCK
| What you want to do | Command |
| --- | --- |
| Install dependencies | `uv sync` | 
| Strictly sync lockfile	| `uv sync --locked` |
| Add dependency | `uv add package-name` |
| Add dev dependency | `uv add --dev package-name` |
| Remove dependency | `uv remove package-name` |
| Run Python module | `uv run python -m medrag.main` |
| Run tests | `uv run pytest` |
| Check code | `uv run ruff check src tests` |
| Format code | `uv run ruff format src tests` |
| Update dependencies | `uv lock --upgrade` |
| Check lockfile | `uv lock --check` |


## Configuration Architecture
| File | Should contain | Should NOT contain |
| --- | --- | --- |
| `pyproject.toml` | Dependencies, metadata, tool settings | Application logic |
| `uv.lock` | Resolved dependency versions | Manually written configuration |
| `.env` | Credentials and environment-specific values | Python code |
| `.env.example` | Placeholder configuration | Real secrets |
| `config.py` | Typed application settings and defaults | Database implementation |
| `encoder.py` | Embedding implementation | Hardcoded environment-specific settings |
| `sqlite.py` | Database operations | Embedding model configuration |



## From pull to run
### 1. Clone the repository
git clone <YOUR_REPOSITORY_URL>

### 2. Enter the project directory
cd <YOUR_PROJECT_DIRECTORY>

### 3. Check that uv is installed
uv --version

### 4. Install the required Python version if necessary
uv python install

### 5. Create the virtual environment and install dependencies
uv sync --locked

### 6. Run the project
uv run python main.py
