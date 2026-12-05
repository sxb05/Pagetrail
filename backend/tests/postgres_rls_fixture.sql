CREATE TABLE public.users (
    id integer PRIMARY KEY,
    username varchar(255) NOT NULL UNIQUE,
    password_hash varchar(255),
    email varchar(255) UNIQUE,
    google_sub varchar(255) UNIQUE
);

CREATE TABLE public.conversations (
    id integer PRIMARY KEY,
    thread_id varchar(255) NOT NULL UNIQUE,
    user_id integer REFERENCES public.users(id),
    name varchar(255) NOT NULL,
    created_at varchar(255),
    updated_at varchar(255)
);

CREATE TABLE public.rag_documents (
    id varchar(36) PRIMARY KEY,
    thread_id varchar(255) NOT NULL,
    content text NOT NULL,
    source varchar(255) NOT NULL,
    embedding text NOT NULL,
    embedding_vector double precision[]
);

INSERT INTO public.users (id, username) VALUES
    (101, 'rls_test_user_a'),
    (202, 'rls_test_user_b');

INSERT INTO public.conversations
    (id, thread_id, user_id, name, created_at, updated_at)
VALUES
    (101, 'rls-test-thread-a', 101, 'User A fixture', '', ''),
    (202, 'rls-test-thread-b', 202, 'User B fixture', '', '');

INSERT INTO public.rag_documents
    (id, thread_id, content, source, embedding, embedding_vector)
VALUES
    ('rls-test-doc-a', 'rls-test-thread-a', 'A private document', 'a.txt', '[]', ARRAY[0.0]),
    ('rls-test-doc-b', 'rls-test-thread-b', 'B private document', 'b.txt', '[]', ARRAY[0.0]);

ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.users FORCE ROW LEVEL SECURITY;
CREATE POLICY users_test_self
    ON public.users
    USING (id = NULLIF(current_setting('app.user_id', true), '')::integer)
    WITH CHECK (id = NULLIF(current_setting('app.user_id', true), '')::integer);

ALTER TABLE public.conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.conversations FORCE ROW LEVEL SECURITY;
CREATE POLICY conversations_test_owner
    ON public.conversations
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::integer)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::integer);

ALTER TABLE public.rag_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.rag_documents FORCE ROW LEVEL SECURITY;
CREATE POLICY rag_documents_test_conversation_owner
    ON public.rag_documents
    USING (
        EXISTS (
            SELECT 1
            FROM public.conversations AS conversation
            WHERE conversation.thread_id = rag_documents.thread_id
              AND conversation.user_id =
                  NULLIF(current_setting('app.user_id', true), '')::integer
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1
            FROM public.conversations AS conversation
            WHERE conversation.thread_id = rag_documents.thread_id
              AND conversation.user_id =
                  NULLIF(current_setting('app.user_id', true), '')::integer
        )
    );

ALTER TABLE public.checkpoints ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.checkpoints FORCE ROW LEVEL SECURITY;
CREATE POLICY checkpoints_test_thread_owner
    ON public.checkpoints
    USING (
        thread_id LIKE
            'user:' || NULLIF(current_setting('app.user_id', true), '') || ':conversation:%'
        AND EXISTS (
            SELECT 1
            FROM public.conversations AS conversation
            WHERE conversation.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::integer
              AND conversation.thread_id =
                      substring(
                          checkpoints.thread_id
                          FROM char_length(
                              'user:' || NULLIF(current_setting('app.user_id', true), '')
                              || ':conversation:'
                          ) + 1
                      )
        )
    )
    WITH CHECK (
        thread_id LIKE
            'user:' || NULLIF(current_setting('app.user_id', true), '') || ':conversation:%'
        AND EXISTS (
            SELECT 1
            FROM public.conversations AS conversation
            WHERE conversation.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::integer
              AND conversation.thread_id =
                      substring(
                          checkpoints.thread_id
                          FROM char_length(
                              'user:' || NULLIF(current_setting('app.user_id', true), '')
                              || ':conversation:'
                          ) + 1
                      )
        )
    );

ALTER TABLE public.checkpoint_blobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.checkpoint_blobs FORCE ROW LEVEL SECURITY;
CREATE POLICY checkpoint_blobs_test_thread_owner
    ON public.checkpoint_blobs
    USING (
        thread_id LIKE
            'user:' || NULLIF(current_setting('app.user_id', true), '') || ':conversation:%'
        AND EXISTS (
            SELECT 1
            FROM public.conversations AS conversation
            WHERE conversation.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::integer
              AND conversation.thread_id =
                      substring(
                          checkpoint_blobs.thread_id
                          FROM char_length(
                              'user:' || NULLIF(current_setting('app.user_id', true), '')
                              || ':conversation:'
                          ) + 1
                      )
        )
    )
    WITH CHECK (
        thread_id LIKE
            'user:' || NULLIF(current_setting('app.user_id', true), '') || ':conversation:%'
        AND EXISTS (
            SELECT 1
            FROM public.conversations AS conversation
            WHERE conversation.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::integer
              AND conversation.thread_id =
                      substring(
                          checkpoint_blobs.thread_id
                          FROM char_length(
                              'user:' || NULLIF(current_setting('app.user_id', true), '')
                              || ':conversation:'
                          ) + 1
                      )
        )
    );

ALTER TABLE public.checkpoint_writes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.checkpoint_writes FORCE ROW LEVEL SECURITY;
CREATE POLICY checkpoint_writes_test_thread_owner
    ON public.checkpoint_writes
    USING (
        thread_id LIKE
            'user:' || NULLIF(current_setting('app.user_id', true), '') || ':conversation:%'
        AND EXISTS (
            SELECT 1
            FROM public.conversations AS conversation
            WHERE conversation.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::integer
              AND conversation.thread_id =
                      substring(
                          checkpoint_writes.thread_id
                          FROM char_length(
                              'user:' || NULLIF(current_setting('app.user_id', true), '')
                              || ':conversation:'
                          ) + 1
                      )
        )
    )
    WITH CHECK (
        thread_id LIKE
            'user:' || NULLIF(current_setting('app.user_id', true), '') || ':conversation:%'
        AND EXISTS (
            SELECT 1
            FROM public.conversations AS conversation
            WHERE conversation.user_id =
                      NULLIF(current_setting('app.user_id', true), '')::integer
              AND conversation.thread_id =
                      substring(
                          checkpoint_writes.thread_id
                          FROM char_length(
                              'user:' || NULLIF(current_setting('app.user_id', true), '')
                              || ':conversation:'
                          ) + 1
                      )
        )
    );

GRANT USAGE ON SCHEMA public TO pagetrail_test_runtime;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT SELECT ON public.users TO pagetrail_test_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE
    ON public.conversations, public.rag_documents,
       public.checkpoints, public.checkpoint_blobs, public.checkpoint_writes
    TO pagetrail_test_runtime;
