# AGCRA setup

## Review a public PR without posting

Install the [quick start dependencies](../README.md#quick-start). In a new checkout, copy `.env.example` to `.env`. Leave an existing `.env` in place. Set `GROQ_API_KEY` from the [Groq console](https://console.groq.com/keys), `LLM_PROVIDER=groq` and `REVIEW_MODEL=openai/gpt-oss-120b`.

```bash
python scripts/run_review.py --repo DarkKnight765/Autonomous_GitHub_Code_Review_Agent --pr 5 --public --dry-run
```

The CLI reads public GitHub data anonymously. The selected model receives file contents, the diff and any enabled context. Keep the generated review JSON private.

## Connect a repository

1. Create a [fine-grained GitHub token](https://github.com/settings/personal-access-tokens/new) restricted to the target repository. Grant [Contents read access](https://docs.github.com/en/rest/repos/contents#get-repository-content) and [Pull requests read and write access](https://docs.github.com/en/rest/pulls/reviews#create-a-review-for-a-pull-request) for posting.
2. Set `GITHUB_TOKEN` and `TARGET_REPO=owner/repository` in `.env`. Generate a separate `GITHUB_WEBHOOK_SECRET` with `python -c "import secrets; print(secrets.token_hex(32))"`.
3. Run `python start_agent.py --check`. A GitHub 401 means the token is rejected. Check the token before enabling posting. Test an authenticated run with `--dry-run` and without `--public`.
4. Run `python start_agent.py` to listen on loopback. For a temporary public endpoint, install `pyngrok`, set `NGROK_AUTH_TOKEN` from [ngrok](https://ngrok.com/docs/gateway/agent/authtokens) and run `python start_agent.py --tunnel` instead. Revoke any previously exposed token.
5. In the target repository's webhook settings, enter the public HTTPS endpoint ending in `/webhook`, choose `application/json`, enter the same webhook secret and select pull request events. The listener rejects missing signatures and unrelated repositories.

Store secrets only in environment variables or the ignored `.env`. Never commit them or paste them into issues. After a key change, restart the listener and update any separately deployed service.
