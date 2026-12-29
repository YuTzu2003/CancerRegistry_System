IF COL_LENGTH('dbo.User_applications', 'ReviewedBy') IS NULL
    ALTER TABLE [dbo].[User_applications] ADD [ReviewedBy] [nvarchar](50) NULL;
IF COL_LENGTH('dbo.User_applications', 'ReviewedAt') IS NULL
    ALTER TABLE [dbo].[User_applications] ADD [ReviewedAt] [datetime] NULL;
GO
