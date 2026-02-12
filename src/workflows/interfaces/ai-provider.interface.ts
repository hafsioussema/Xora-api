export interface IAiProvider {
    /**
     * Generates a workflow configuration based on a user prompt.
     * @param prompt The user's description of the desired workflow.
     * @returns A promise that resolves to the workflow configuration object.
     */
    generateWorkflow(prompt: string): Promise<any>;
}
