-- Run only on the isolated M1 verification database after the workspace bootstrap.
BEGIN;
INSERT INTO workspaces (id, name)
VALUES ('25715a9d-b9b1-4340-bc92-e9219ebef56e', 'Unrelated Workspace');
INSERT INTO projects (id, workspace_id, name)
VALUES ('4fd2ee2c-7c50-415b-85a2-297ac5021fab', '25715a9d-b9b1-4340-bc92-e9219ebef56e', 'Unrelated Project');
INSERT INTO environments (id, project_id, name, stage)
VALUES ('e0684137-be30-4660-a16e-05f8fa357261', '4fd2ee2c-7c50-415b-85a2-297ac5021fab', 'Unrelated Sandbox', 'SANDBOX');
COMMIT;
