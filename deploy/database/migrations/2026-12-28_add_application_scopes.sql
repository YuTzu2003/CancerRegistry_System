-- Scopes granted by a data-maintenance key, for example 'indicator,national'.
-- NULL marks applications created before scopes existed; they keep full access.
IF COL_LENGTH('dbo.User_applications', 'Scopes') IS NULL
    ALTER TABLE [dbo].[User_applications] ADD [Scopes] [nvarchar](100) NULL;
GO
