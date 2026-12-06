import os
from openai import OpenAI, APIError, RateLimitError

# ប្រាកដថាអ្នកបានកំណត់ OPENAI_API_KEY ក្នុង Environment Variables (ឬឯកសារ .env) រួចហើយ
# ឧទាហរណ៍៖ export OPENAI_API_KEY="sk-proj-..."
client = OpenAI()

def ask_chatgpt(prompt: str) -> str:
    try:
        response = client.responses.create(
            model="gpt-5-mini",  # ឬប្តូរទៅម៉ូដែល OpenAI ផ្សេងទៀតដែលអ្នកចង់ប្រើ
            instructions="អ្នកជាជំនួយការឆ្លើយសំណួរខ្លី ងាយយល់ ជាភាសាខ្មែរ។",
            input=prompt,
        )
        return response.output_text
    except RateLimitError:
        return "កំហុស៖ អស់ទឹកប្រាក់ (Quota) ឬផ្ញើសំណើញឹកញាប់ពេក។ សូមពិនិត្យមើល Billing ក្នុងគណនី OpenAI របស់អ្នក។"
    except APIError as e:
        return f"កំហុសពីប្រព័ន្ធ OpenAI API៖ {e}"
    except Exception as e:
        return f"មានបញ្ហាបច្ចេកទេស៖ {e}"

if __name__ == "__main__":
    # សាកល្បងហៅប្រើមុខងារ
    user_question = "សួស្តី! ជួយប្រាប់ពាក្យសួស្តីខ្លីៗមួយ។"
    print("សំណួរ៖", user_question)
    print("ចម្លើយ៖", ask_chatgpt(user_question))