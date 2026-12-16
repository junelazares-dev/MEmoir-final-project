from google import genai

client = genai.Client()  # Reads GEMINI_API_KEY

response = client.models.generate_content(
    model="gemini-3.5-flash-lite",
    contents="Explain APIs in one sentence."
)

print(response.text)
