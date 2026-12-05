
# src/medrag/main.py

from medrag.config import settings


def main():
    print("================================")
    print("       Welcome to MedRAG")
    print("================================")

    print(f"Environment: {settings.environment}")
    print(f"Embedding model: {settings.embedding_model}")
    print(f"Chunk size: {settings.chunk_size}")
    print(f"Database: {settings.database_url}")

    print("\nMedRAG initialized successfully!")


if __name__ == "__main__":
    main()
